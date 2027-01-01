"""Payload-free Gateway timing observations for the conversation transcript."""
import asyncio
from sandbox_harness.common.events.stream_timing import record_stage
from .model_errors import CODES, Rejection, rejection
from dataclasses import dataclass
import json
import logging
import math
import time
import uuid
import sandbox_harness.common.observability.observability as obs
from opentelemetry import trace
from opentelemetry.trace import SpanKind,Status,StatusCode
from sandbox_harness.common.contracts.errors import TURN_FAILURES, error_reference, MODEL_TRANSPORT_CODES, model_http_failure
from sandbox_harness.common.contracts.domain import (EventKind, RuntimeEvent)

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class ModelTokenUsage:
    ordinary_input_tokens:int=0
    cache_read_input_tokens:int=0
    cache_write_input_tokens:int=0
    output_tokens:int=0

    @property
    def input_tokens(self)->int:
        return self.ordinary_input_tokens+self.cache_read_input_tokens+self.cache_write_input_tokens

    def budget_charge(self,cache_read_percent:int,cache_write_percent:int)->int:
        return (self.ordinary_input_tokens+self.output_tokens
            +math.ceil(self.cache_read_input_tokens*cache_read_percent/100)
            +math.ceil(self.cache_write_input_tokens*cache_write_percent/100))



# Only bounded structured facts classify errors. Never log upstream messages.
def model_failure_code(status, code, probe):
    if probe.output_limit_reached and code in {"", "stream_incomplete"}:
        return "model_output_limit_reached"
    if code and code not in {"stream_incomplete", "model_response_failed"}:
        return MODEL_TRANSPORT_CODES.get(code, code)
    if probe.reported_code:
        return CODES[probe.reported_code]
    if status in (400,422) or (probe.failed and status==200):
        specific=probe.rejection.input_failure()
        if specific:return specific
    http_code=model_http_failure(status)
    if http_code:
        return http_code
    if code or probe.failed or status is None or status >= 400:
        return MODEL_TRANSPORT_CODES.get(code, code or "model_response_failed")
    return ""


class OutputProbe:
    def __init__(self):
        self.buffer = b''
        self.json_overflow = False
        self.discard_line = False
        self.failed = False
        self.reported_code = ""
        self.rejection = Rejection()
        self.output_limit_reached = False
        self.output_limit_usage: ModelTokenUsage | None = None
        self.failure_usage: ModelTokenUsage | None = None
        self.completed = False
        self.input_tokens = None
        self.output_tokens = None
        self.token_usage=ModelTokenUsage()
        self.messages_output_reported = False
        self.completed_usage: ModelTokenUsage | None = None
        self.output_characters=0
        self.response_characters=0

    @staticmethod
    def _count(value):
        return value if isinstance(value,int) and not isinstance(value,bool) and 0<=value<2**63 else None

    def _failure(self, value):
        self.failed = True
        if not isinstance(value,dict):
            return
        error = value.get("error")
        if not isinstance(error,dict):
            return
        facts=rejection(error)
        if facts.marker and not self.reported_code:
            self.reported_code=facts.marker
        if self.rejection==Rejection() or (facts.marker and not self.rejection.marker):
            self.rejection=facts

    @classmethod
    def _verified_responses_usage(cls,response):
        """Only the terminal Responses receipt may replace a conservative charge."""
        if not isinstance(response,dict):
            return None
        usage=response.get("usage")
        if not isinstance(usage,dict):
            return None
        total=cls._count(usage.get("input_tokens"))
        output=cls._count(usage.get("output_tokens"))
        if not total or output is None:
            return None
        if "total_tokens" in usage and cls._count(usage["total_tokens"])!=total+output:
            return None
        # Do not combine counters from different protocols or partial events.
        if any(k in usage for k in ("cache_read_input_tokens","cache_creation_input_tokens",
                "prompt_cache_hit_tokens","prompt_cache_miss_tokens","prompt_tokens_details",
                "prompt_tokens","completion_tokens")):
            return None
        details=usage.get("input_tokens_details",{})
        if not isinstance(details,dict):
            return None
        read=cls._count(details.get("cached_tokens",0))
        write=cls._count(details.get("cache_write_tokens",0))
        if read is None or write is None or read+write>total:
            return None
        return ModelTokenUsage(total-read-write,read,write,output)

    def _incomplete(self,response)->None:
        self.failed=True
        details=response.get('incomplete_details') if isinstance(response,dict) else None
        if isinstance(details,dict) and details.get('reason')=='content_filter':
            self.reported_code = 'content_filter'
            self.failure_usage=self._verified_responses_usage(response)
        if isinstance(details,dict) and details.get('reason')=='max_output_tokens':
            self.output_limit_reached=True
            self.output_limit_usage=self._verified_responses_usage(response)

    def _usage(self,usage:dict)->None:
        output=self._count(usage.get('output_tokens',usage.get('completion_tokens')))
        if output is not None:
            self.output_tokens=output
            current=self.token_usage
            self.token_usage=ModelTokenUsage(current.ordinary_input_tokens,
                current.cache_read_input_tokens,current.cache_write_input_tokens,output)
        total=self._count(usage.get('input_tokens',usage.get('prompt_tokens')))
        if total is None:return
        read=self._count(usage.get('cache_read_input_tokens'))
        write=self._count(usage.get('cache_creation_input_tokens'))
        if read is not None or write is not None:
            ordinary=total;read=read or 0;write=write or 0;logical=ordinary+read+write
        else:
            details=(usage.get('input_tokens_details') or usage.get('prompt_tokens_details') or {})
            if not isinstance(details,dict):details={}
            read=self._count(details.get('cached_tokens'))
            if read is None:read=self._count(usage.get('prompt_cache_hit_tokens'))
            write=self._count(details.get('cache_write_tokens')) or 0
            miss=self._count(usage.get('prompt_cache_miss_tokens'))
            read=read or 0
            ordinary=(miss if miss is not None else total-read-write)
            if ordinary<0 or ordinary+read+write>total:
                ordinary=total;read=0;write=0
            logical=total
        self.input_tokens=logical
        self.token_usage=ModelTokenUsage(ordinary,read,write,self.output_tokens or 0)

    def feed(self, chunk: bytes) -> bool:
        if self.json_overflow:
            return False
        if self.discard_line:
            _,boundary,chunk=chunk.partition(b'\n')
            if not boundary:return False
            self.discard_line=False
        self.buffer += chunk
        # A non-stream JSON receipt may be pretty printed or end in LF. Keep
        # only a complete bounded document, never classify a truncated suffix.
        if self.buffer.lstrip().startswith(b'{'):
            if len(self.buffer) > 262144:
                self.buffer = b''
                self.json_overflow = True
            return False
        lines = self.buffer.split(b'\n')
        self.buffer = lines.pop()
        if len(self.buffer)>262144:
            self.buffer=b""
            self.discard_line=True
        output = False
        for line in lines:
            if len(line)>262144 or not line.startswith(b'data:'):
                continue
            try:
                value = json.loads(line[5:])
            except (ValueError, UnicodeError, RecursionError):
                continue
            if not isinstance(value, dict):
                continue
            for candidate in (value,value.get('response'),value.get('message')):
                usage=candidate.get('usage') if isinstance(candidate,dict) else None
                if not isinstance(usage,dict):continue
                self._usage(usage)
            kind = value.get('type', '')
            if not isinstance(kind, str):
                continue
            if kind == "response.completed":
                response = value.get("response")
                if isinstance(response, dict) and response.get("status") == "completed":
                    self.completed_usage = self._verified_responses_usage(response)
            if kind == "message_delta" and isinstance(value.get("usage"), dict):
                self.messages_output_reported = self._count(value["usage"].get("output_tokens")) is not None
            if kind in {'error','response.failed'} or (not kind and isinstance(value.get('error'),dict)):
                self._failure(value)
                self._failure(value.get('response'))
                if kind == 'error' and not self.reported_code:
                    self._failure({'error':value})
            if kind=="response.failed":
                response=value.get("response")
                if isinstance(response,dict) and response.get("status")=="failed":
                    self.failure_usage=self._verified_responses_usage(response)
            if kind=='response.incomplete':self._incomplete(value.get('response'))
            self.completed |= kind in {'response.completed', 'message_stop'}
            text='';response_text=''
            if kind=='response.output_text.delta' and isinstance(value.get('delta'),str):
                text=value['delta'];response_text=text
            elif kind in {'response.reasoning_summary_text.delta',
                          'response.reasoning_text.delta',
                          'response.function_call_arguments.delta'} and isinstance(
                              value.get('delta'),str):
                response_text=value['delta']
            elif kind=='content_block_delta':
                delta=value.get('delta') if isinstance(value.get('delta'),dict) else {}
                if isinstance(delta.get('text'),str):text=delta['text']
                response_text=''.join(delta[key] for key in ('text','thinking','partial_json')
                    if isinstance(delta.get(key),str))
            elif isinstance(value.get('choices'),list):
                deltas=[choice['delta'] for choice in value['choices']
                    if isinstance(choice,dict) and isinstance(choice.get('delta'),dict)]
                contents=[delta.get('content') for delta in deltas]
                text=''.join(content for content in contents if isinstance(content,str))
                generated=[]
                for delta in deltas:
                    for key in ('content','reasoning_content'):
                        if isinstance(delta.get(key),str):generated.append(delta[key])
                    for call in delta.get('tool_calls',[]) if isinstance(
                            delta.get('tool_calls'),list) else []:
                        function=call.get('function') if isinstance(call,dict) else None
                        if not isinstance(function,dict):continue
                        generated.extend(function[key] for key in ('name','arguments')
                            if isinstance(function.get(key),str))
                response_text=''.join(generated)
            self.output_characters+=len(text)
            self.response_characters+=len(response_text)
            if kind in {'response.output_text.delta', 'response.reasoning_summary_text.delta',
                        'response.reasoning_text.delta', 'response.function_call_arguments.delta'}:
                output |= bool(value.get('delta'))
            elif kind == 'content_block_delta':
                delta = value.get('delta') if isinstance(value.get('delta'), dict) else {}
                output |= any(bool(delta.get(key)) for key in ('text', 'thinking', 'partial_json'))
            elif kind == 'response.output_item.added':
                item = value.get('item') if isinstance(value.get('item'), dict) else {}
                output |= item.get('type') == 'function_call'
            elif isinstance(value.get('choices'), list):
                output |= any(bool((choice.get('delta') or {}).get('content') or
                                   (choice.get('delta') or {}).get('tool_calls')) for choice in value['choices'] if isinstance(choice, dict) and isinstance(choice.get('delta'), dict))
        return output

    def finish(self, http_status=None) -> None:
        if self.buffer.startswith(b'data:'):
            self.feed(b'\n')
        raw = self.buffer.strip()
        if not raw:
            return
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            return
        if not isinstance(value, dict):
            return
        if value.get("status") == "completed":
            self.completed_usage = self._verified_responses_usage(value)
        if value.get("status")=="failed":
            self.failure_usage=self._verified_responses_usage(value)
        if value.get('status')=='incomplete':self._incomplete(value)
        if value.get('status') == 'failed' or isinstance(value.get('error'),dict):
            self._failure(value)
            if isinstance(value.get('response'),dict) and isinstance(value['response'].get('error'),dict):
                self._failure(value['response'])
        elif http_status in (400,422):
            detail=value.get("detail")
            if isinstance(detail,list):detail=detail[0] if detail else None
            self._failure({"error":detail if isinstance(detail,dict) else value})
        for candidate in (value,value.get('response'),value.get('message')):
            usage=candidate.get('usage') if isinstance(candidate,dict) else None
            if not isinstance(usage,dict):continue
            self._usage(usage)

class ModelActivity:
    def __init__(self, store, claims, progress_persist_seconds:float=5,
                 progress_live_seconds:float=.1):
        self.store = store
        self.claims = claims
        self.request_id = uuid.uuid4().hex
        self.item_id = None
        self.started = time.monotonic()
        self.first_output_ms = None
        self.header_ms = None
        self.upstream_request_id = ""
        self.probe = OutputProbe()
        self.finished = False
        self.span = None
        self.progress_persist_seconds=progress_persist_seconds
        self.progress_live_seconds=progress_live_seconds
        self.last_character_update=0
        self.last_character_update_at=self.started
        self.last_live_character_update=0
        self.last_live_character_update_at=self.started
        self.last_live_output_character_update=0
        self.live_character_target=0
        self.live_output_character_target=0
        self.live_character_task=None
        self._progress_task=None
        self._progress_target=None
        self.publish_live_progress=True

    async def _observe(self, awaitable):
        try:
            return await asyncio.wait_for(awaitable, timeout=2)
        except Exception:
            logger.warning('Model timing persistence unavailable turn=%s request=%s',
                self.claims.turn_id, self.request_id, exc_info=True)
            return None

    async def start(self):
        event = await self._observe(self.store.persist_runtime_event(
            self.claims.thread_id, self.claims.turn_id,
            RuntimeEvent(kind=EventKind.STEP_STARTED, payload={
                'name': f'等待 {self.claims.model} 响应', 'model': self.claims.model,
                'model_request_id': self.request_id, 'phase': 'waiting',
                'job_id': getattr(self.claims,'job_id',''),
            }), 'gateway:' + self.request_id))
        if event:
            self.item_id = event.item_id
            self.publish_live_progress = not getattr(event, "task_mode", False)
        self.started = time.monotonic()
        self.last_character_update_at = self.started
        self.span=obs._PROVIDER.get_tracer('updream-harness').start_span('model.request',kind=SpanKind.CLIENT,
            attributes=obs.sanitize({'turn_id':self.claims.turn_id,'thread_id':self.claims.thread_id,
                'sandbox_id':getattr(self.claims,'sandbox_id',''),'model':self.claims.model,'model_request_id':self.request_id}))
        with trace.use_span(self.span,end_on_exit=False):
            obs.event('model.request.started',turn_id=self.claims.turn_id,model=self.claims.model,model_request_id=self.request_id)

    async def observe(self, chunk):
        before=self.probe.response_characters
        has_output = self.probe.feed(chunk)
        observed_at=time.monotonic()
        if self.first_output_ms is None and has_output:
            self.first_output_ms = round((observed_at - self.started) * 1000)
            if self.span:
                with trace.use_span(self.span,end_on_exit=False):
                    obs.event('model.first_output',turn_id=self.claims.turn_id,model=self.claims.model,model_request_id=self.request_id,first_output_ms=self.first_output_ms)
                    harness=getattr(self.claims,'harness','unknown')
                    obs.business_metric('updream.turn.first_output.duration',self.first_output_ms,
                        harness=getattr(harness,'value',harness) or 'unknown')
            self.last_character_update=self.probe.response_characters
            self.last_character_update_at=observed_at
            self.last_live_character_update_at=observed_at
            self._queue_live_character_progress()
            self._queue_progress()
            return
        changed=self.probe.response_characters>before
        if changed and (self.last_live_character_update==0 or
                observed_at-self.last_live_character_update_at>=self.progress_live_seconds):
            self.last_live_character_update_at=observed_at
            self._queue_live_character_progress()
        if changed and observed_at-self.last_character_update_at>=self.progress_persist_seconds:
            self.last_character_update=self.probe.response_characters
            self.last_character_update_at=observed_at
            self._queue_progress()

    def _queue_progress(self):
        if self.finished or not self.item_id:
            return
        self._progress_target=(self.probe.output_characters,self.probe.response_characters)
        if self._progress_task is None or self._progress_task.done():
            self._progress_task=asyncio.create_task(self._write_progress())

    async def _write_progress(self):
        while self._progress_target is not None:
            output,response=self._progress_target
            self._progress_target=None
            started=time.monotonic()
            try:
                await self.update('streaming','in_progress',
                    output_characters=output,response_characters=response)
            finally:
                record_stage('progress_write',time.monotonic()-started,request_id=self.request_id)

    async def flush_progress(self):
        if self._progress_task:
            await self._progress_task

    def _queue_live_character_progress(self)->None:
        if not self.publish_live_progress or not hasattr(self.store,'publish_model_activity_progress'):return
        self.live_character_target=max(self.live_character_target,
            self.probe.response_characters)
        self.live_output_character_target=max(self.live_output_character_target,
            self.probe.output_characters)
        if self.live_character_task is None or self.live_character_task.done():
            self.live_character_task=asyncio.create_task(
                self._publish_live_character_progress(),name='model-character-'+self.request_id)

    async def _publish_live_character_progress(self)->None:
        try:
            while (self.last_live_character_update<self.live_character_target
                    or self.last_live_output_character_update<self.live_output_character_target):
                count=self.live_character_target;output=self.live_output_character_target
                await self._observe(self.store.publish_model_activity_progress(
                    turn_id=self.claims.turn_id,job_id=getattr(self.claims,'job_id',''),
                    model_request_id=self.request_id,output_characters=output,
                    response_characters=count))
                self.last_live_character_update=count
                self.last_live_output_character_update=output
        finally:
            self.live_character_task=None
            if (self.last_live_character_update<self.live_character_target
                    or self.last_live_output_character_update<self.live_output_character_target):
                self._queue_live_character_progress()

    async def update(self, phase, status, **extra):
        if not self.item_id:
            return
        elapsed = round((time.monotonic() - self.started) * 1000)
        await self._observe(self.store.update_model_activity(self.item_id, phase=phase, status=status,
            payload={'model': self.claims.model, 'model_request_id': self.request_id,
                     'job_id':getattr(self.claims,'job_id',''),
                     'first_output_ms': self.first_output_ms, 'header_ms': self.header_ms,
                     'elapsed_ms': elapsed, **extra}))

    async def finish(self, status_code=None, error_code=''):
        if self.finished:
            return
        await asyncio.shield(self.flush_progress())
        if self.finished:
            return
        self.finished = True
        self.probe.finish(status_code)
        self._queue_live_character_progress()
        usage=self.probe.token_usage
        original_code = error_code
        error_code = model_failure_code(status_code, error_code, self.probe)
        failed = bool(error_code or self.probe.failed or status_code is None or status_code >= 400)
        if self.span:
            if error_code:
                job_id=getattr(self.claims,"job_id","")
                facts=self.probe.rejection
                reference=error_reference("job-worker" if job_id else "broker",
                    job_id or self.claims.turn_id,error_code) if error_code in TURN_FAILURES else ""
                obs.event("model.failure.diagnosed",turn_id=self.claims.turn_id,job_id=job_id or None,
                    model_request_id=self.request_id,error_code=error_code,
                    failure_stage=TURN_FAILURES.get(error_code,("internal",))[0],
                    troubleshooting_id=reference,upstream_request_id=self.upstream_request_id or None,
                    source=facts.field or None,kind=facts.hint or None,
                    reason=facts.code or self.probe.reported_code or
                        (original_code if original_code in MODEL_TRANSPORT_CODES else "unreported"),
                    **{"error.type":facts.kind or None,"http.response.status_code":status_code})
            self.span.set_attributes(obs.sanitize({'duration_ms':round((time.monotonic()-self.started)*1000,3),'header_ms':self.header_ms,'first_output_ms':self.first_output_ms,'outcome':'failed' if failed else 'success'}))
            if failed:self.span.set_status(Status(StatusCode.ERROR))
            with trace.use_span(self.span,end_on_exit=False):
                obs.event('model.request.finished',level=logging.ERROR if failed else logging.INFO,turn_id=self.claims.turn_id,model=self.claims.model,model_request_id=self.request_id,input_tokens=self.probe.input_tokens,ordinary_input_tokens=usage.ordinary_input_tokens,cache_read_input_tokens=usage.cache_read_input_tokens,cache_write_input_tokens=usage.cache_write_input_tokens,output_tokens=self.probe.output_tokens,usage_source='provider_reported' if self.probe.input_tokens is not None or self.probe.output_tokens is not None else 'unavailable',header_ms=self.header_ms,first_output_ms=self.first_output_ms,duration_ms=round((time.monotonic()-self.started)*1000),outcome='failed' if failed else 'success',error_code=error_code,failure_origin=obs.failure_origin(error_code or ('model_response_failed' if self.probe.failed else ''),status_code) if failed else None,**{'http.response.status_code':status_code})
            self.span.end()
        fields = {}
        if error_code in TURN_FAILURES:
            phase, message, action = TURN_FAILURES[error_code]
            fields = {"failed_phase":phase, "error_message":message, "error_action":action}
        await self.update('failed' if failed else 'completed', 'failed' if failed else 'completed',
                          http_status=status_code,error_code=error_code,**fields,
                          input_tokens=self.probe.input_tokens,ordinary_input_tokens=usage.ordinary_input_tokens,
                          cache_read_input_tokens=usage.cache_read_input_tokens,
                          cache_write_input_tokens=usage.cache_write_input_tokens,
                          output_tokens=self.probe.output_tokens,
                          output_characters=self.probe.output_characters,
                          response_characters=self.probe.response_characters)
