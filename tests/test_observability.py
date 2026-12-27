import asyncio
import ast
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import shutil
import threading
import time
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import pytest
import httpx
from fastapi import FastAPI,Request
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
import sandbox_harness.common.observability.observability as obs
from sandbox_harness.common.observability.diagnostics import DiagnosticCapture
from sandbox_harness.tools.log_query import (query)
from sandbox_harness.common.observability.telemetry_ingest import (decode_otlp)


def test_runtime_console_json_handler_emits_safe_fixed_schema():
    stream=io.StringIO()
    handler=obs.runtime_console_handler('runtime',stream)
    assert handler is not None
    record=logging.LogRecord('updream.events',logging.WARNING,__file__,1,
        'runtime.configured',(),None)
    record.event_name='runtime.configured'
    record.event_attributes={
        'updream.sandbox_id':'sandbox-1','updream.thread_id':'thread-1',
        'updream.turn_id':'turn-1','updream.job_id':'job-1',
        'updream.execution_id':'execution-1','updream.state':'ready',
        'password':'do-not-log','reason':'token=do-not-log',
    }

    handler.emit(record)

    row=json.loads(stream.getvalue())
    assert row['schema_version']==1
    assert row['service']=='runtime' and row['event']=='runtime.configured'
    assert row['level']=='WARNING' and row['timestamp'].endswith('+00:00')
    assert {key:row[key] for key in ('sandbox_id','thread_id','turn_id','job_id','execution_id')}=={
        'sandbox_id':'sandbox-1','thread_id':'thread-1','turn_id':'turn-1',
        'job_id':'job-1','execution_id':'execution-1'}
    assert row['state']=='ready' and row['reason']=='[REDACTED]'
    assert 'password' not in row and 'do-not-log' not in stream.getvalue()


def test_console_json_handler_is_limited_to_sandbox_runtime_processes():
    assert obs.runtime_console_handler('runtime',io.StringIO()) is not None
    assert obs.runtime_console_handler('runtime-bootstrap',io.StringIO()) is not None
    assert obs.runtime_console_handler('api',io.StringIO()) is None
    assert obs.runtime_console_handler('gateway',io.StringIO()) is None

@pytest.fixture
def telemetry(tmp_path,monkeypatch):
    value=obs.Telemetry('test',tmp_path/'logs')
    monkeypatch.setattr(obs,'_PROVIDER',value.provider);monkeypatch.setattr(obs,'_TELEMETRY',value)
    root=logging.getLogger();old=root.level;root.setLevel(logging.INFO);root.addHandler(value.handler)
    yield value
    value.close();root.setLevel(old)


def rows(value):
    assert value.flush(5)
    return [json.loads(line) for path in value.sink.root.glob('*.telemetry.jsonl') for line in path.read_text().splitlines()]


def runtime_metrics_request(metric_name='updream.operation.count',attribute_name='operation.name'):
    payload=ExportMetricsServiceRequest();resource=payload.resource_metrics.add()
    for key,value in {'service.namespace':'updream-harness','service.name':'runtime',
        'service.instance.id':'a'*32}.items():
        attribute=resource.resource.attributes.add();attribute.key=key
        attribute.value.string_value=value
    scope=resource.scope_metrics.add();scope.scope.name='updream-harness'
    metric=scope.metrics.add();metric.name=metric_name
    if metric_name=='updream.operation.duration':
        metric.unit='ms';metric.description='Application operation duration'
        point=metric.histogram.data_points.add();point.count=1;point.sum=12.5
        point.bucket_counts.extend([0,1]);point.explicit_bounds.append(10)
        metric.histogram.aggregation_temporality=2
    else:
        metric.unit='{event}' if metric_name=='updream.telemetry.condition' else '{operation}'
        metric.description=('Application telemetry health conditions'
            if metric_name=='updream.telemetry.condition' else 'Completed application operations')
        point=metric.sum.data_points.add();point.as_int=1
        metric.sum.aggregation_temporality=2;metric.sum.is_monotonic=True
    attribute=point.attributes.add();attribute.key=attribute_name
    attribute.value.string_value=('success' if attribute_name=='operation.outcome' else
        'dropped_records' if attribute_name=='telemetry.condition' else 'runtime.execution')
    if metric_name.startswith('updream.operation.') and attribute_name=='operation.name':
        outcome=point.attributes.add();outcome.key='operation.outcome';outcome.value.string_value='success'
    return payload


def test_runtime_metrics_ingest_accepts_only_bounded_contract():
    from sandbox_harness.common.observability.telemetry_ingest import validate_otlp_metrics
    claims=SimpleNamespace(turn_id='turn',thread_id='thread',sandbox_id='sandbox')
    assert validate_otlp_metrics(runtime_metrics_request().SerializeToString(),claims)==1
    assert validate_otlp_metrics(runtime_metrics_request(
        'updream.operation.duration').SerializeToString(),claims)==1
    assert validate_otlp_metrics(runtime_metrics_request(
        'updream.telemetry.condition','telemetry.condition').SerializeToString(),claims)==1
    with pytest.raises(ValueError,match='metric_name_invalid'):
        validate_otlp_metrics(runtime_metrics_request('provider.private').SerializeToString(),claims)
    with pytest.raises(ValueError,match='metric_attributes_invalid'):
        validate_otlp_metrics(runtime_metrics_request(attribute_name='thread_id').SerializeToString(),claims)
    exemplar_payload=runtime_metrics_request()
    point=exemplar_payload.resource_metrics[0].scope_metrics[0].metrics[0].sum.data_points[0]
    exemplar=point.exemplars.add();attribute=exemplar.filtered_attributes.add()
    attribute.key='prompt';attribute.value.string_value='must-not-relay'
    with pytest.raises(ValueError,match='metric_exemplar_invalid'):
        validate_otlp_metrics(exemplar_payload.SerializeToString(),claims)


def test_event_field_contract_rejects_unknown_fields_in_strict_mode():
    with pytest.raises(ValueError,match='unknown_telemetry_fields:private_payload'):
        obs.sanitize({'turn_id':'turn-1','private_payload':'do-not-log'},strict=True)


def test_event_field_contract_reports_unknown_fields_without_payload(telemetry):
    obs.event('test.schema',turn_id='turn-1',private_payload='do-not-log')

    records=rows(telemetry)
    violation=next(row for row in records if row['event_name']=='telemetry.schema_violation')
    assert violation['attributes']['updream.schema_event_name']=='test.schema'
    assert violation['attributes']['updream.unknown_fields']=='private_payload'
    assert violation['attributes']['updream.unknown_field_count']==1
    assert telemetry.status()['schema_violations']==1
    assert 'do-not-log' not in json.dumps(records)


def test_critical_event_contract_reports_missing_required_fields(telemetry):
    obs.event('job.submission.started',job_id='job-1')
    violation=next(row for row in rows(telemetry) if row['event_name']=='telemetry.schema_violation')
    assert violation['attributes']['updream.violation_kind']=='missing'
    assert set(violation['attributes']['updream.missing_fields'].split(','))=={
        'generation','state_after','worker_id'}


def test_static_observability_calls_use_canonical_declared_fields():
    from sandbox_harness.common.observability.schema import ALIASES,canonical_name
    failures=[]
    for path in (Path(__file__).parents[1]/'src').rglob('*.py'):
        tree=ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node,ast.Call):continue
            function=node.func.id if isinstance(node.func,ast.Name) else (
                node.func.attr if isinstance(node.func,ast.Attribute) else '')
            if function not in {'event','operation','bind','enrich'}:continue
            for keyword in node.keywords:
                if keyword.arg is None or keyword.arg in {'level','exc','parent','new_trace','kind'}:continue
                if canonical_name(keyword.arg) is None or keyword.arg in ALIASES:
                    failures.append(f'{path.relative_to(Path(__file__).parents[1])}:{node.lineno}:{keyword.arg}')
    assert failures==[]


def test_log_path_and_filename_are_configurable_but_confined(tmp_path):
    data_root=tmp_path/'state';default=data_root/'logs'
    root,template=obs.resolve_log_storage(default,data_root=data_root,
        configured_dir='custom/logs',filename_template='{service}.{instance}.jsonl')
    sink=obs.JsonSink(root,'api','instance-1',filename_template=template)
    assert sink.path==data_root/'custom/logs'/'api.instance-1.jsonl'
    with pytest.raises(ValueError,match='log_directory_outside_data_root'):
        obs.resolve_log_storage(default,data_root=data_root,configured_dir='../outside')
    for value in ('../escape.jsonl','nested/{service}.jsonl','{unknown}.jsonl'):
        with pytest.raises(ValueError,match='invalid_log_filename_template'):
            obs.resolve_log_storage(default,data_root=data_root,filename_template=value)


def test_settings_centralize_operational_log_configuration(tmp_path):
    from sandbox_harness.common.configuration.config import Settings
    settings=Settings(data_root=tmp_path,log_level='DEBUG',log_file_enabled=False,
        log_stdout_enabled=True,log_dir=Path('service-logs'),
        log_file_template='{service}.{instance}.jsonl',log_queue_size=321,
        log_ring_capacity=654,log_max_bytes=8_000_000,runtime_log_max_bytes=4_000_000,
        log_segment_bytes=2_000_000,log_segment_max_age_seconds=600,
        log_retention_days=3,log_otlp_timeout_seconds=7,log_schema_strict=True,
        diagnostic_capture='payload',diagnostic_dir=Path('captures'),
        diagnostic_file_template='{service}.{session}.diagnostic.jsonl',
        diagnostic_capture_session='trace-debug',diagnostic_trace_id='a'*32,
        diagnostic_max_body_bytes=1234,diagnostic_max_bytes=5678,diagnostic_ttl_hours=6)

    host=obs.telemetry_configuration('api',tmp_path/'logs',settings)
    runtime=obs.telemetry_configuration('runtime',tmp_path/'logs',settings)

    assert host['root']==tmp_path/'service-logs'
    assert host['file_enabled'] is False and host['stdout_enabled'] is True
    assert host['filename_template']=='{service}.{instance}.jsonl'
    assert host['level']=='DEBUG' and host['queue_size']==321 and host['ring_capacity']==654
    assert host['max_bytes']==8_000_000 and runtime['max_bytes']==4_000_000
    assert host['segment_bytes']==2_000_000 and host['segment_max_age_seconds']==600
    assert host['days']==3 and host['otlp_timeout_seconds']==7 and host['schema_strict'] is True
    diagnostic=DiagnosticCapture.from_settings(settings,'api','instance')
    assert diagnostic.root==tmp_path/'captures' and diagnostic.mode=='payload'
    assert diagnostic.path.name=='api.trace-debug.diagnostic.jsonl'
    assert diagnostic.trace_id=='a'*32 and diagnostic.max_body_bytes==1234
    assert diagnostic.max_bytes==5678 and diagnostic.ttl_seconds==6*3600


def test_file_telemetry_can_be_disabled_for_platform_collected_stdout(tmp_path):
    value=obs.Telemetry('api',tmp_path/'logs',file_enabled=False)
    try:
        value.put('import',{'signal':'log','event_name':'test.record','attributes':{}})
        assert value.flush(3)
        assert value.sink is None and not (tmp_path/'logs').exists()
    finally:
        value.close()


def test_runtime_code_digest_is_the_service_release_when_host_release_is_absent(monkeypatch):
    monkeypatch.delenv('SANDBOX_HARNESS_RELEASE',raising=False)
    monkeypatch.setenv('SANDBOX_RUNTIME_CODE_DIGEST','a'*64)
    assert obs.configured_release()=='a'*64
    monkeypatch.setenv('SANDBOX_HARNESS_RELEASE','host-release')
    assert obs.configured_release()=='host-release'


def test_diagnostic_capture_is_disabled_by_default_and_payload_requires_debug(tmp_path):
    disabled=DiagnosticCapture(tmp_path/'disabled','api','instance',mode='off')
    assert disabled.record_http(direction='ingress',method='POST',url='https://example.test/private?token=x',
        request_headers={},request_body=b'private',response_headers={},response_body=b'',status_code=200) is False
    assert not list((tmp_path/'disabled').glob('*'))
    with pytest.raises(ValueError,match='diagnostic_payload_requires_debug'):
        DiagnosticCapture(tmp_path/'invalid','api','instance',mode='payload',log_level='INFO')


def test_diagnostic_payload_redacts_json_headers_and_urls_and_hashes_binary(tmp_path):
    capture=DiagnosticCapture(tmp_path/'diagnostics','gateway','instance',mode='payload',log_level='DEBUG',
        session='session-1',max_body_bytes=1024,max_bytes=1024*1024,ttl_hours=24)
    secret='sk-SUPER_PRIVATE_CREDENTIAL_12345'
    assert capture.record_http(direction='egress',method='POST',
        url='https://user:password@example.test/v1/generate?token='+secret,
        request_headers={'content-type':'application/json','authorization':'Bearer '+secret,'x-api-key':secret},
        request_body=json.dumps({'prompt':'private prompt','password':secret,'count':2}).encode(),
        response_headers={'content-type':'application/octet-stream','set-cookie':'secret='+secret},
        response_body=b'\x00\x01binary-data',status_code=201)

    path=next((tmp_path/'diagnostics').glob('*.diagnostic.jsonl'))
    row=json.loads(path.read_text())
    serialized=json.dumps(row)
    assert secret not in serialized and 'user:password@' not in serialized
    assert row['url']=='https://example.test/v1/generate'
    assert row['request']['body']['json']=={'prompt':'private prompt','password':'[REDACTED]','count':2}
    assert row['request']['headers']=={'content-type':'application/json'}
    assert row['response']['headers']=={'content-type':'application/octet-stream'}
    assert row['response']['body']['sha256']==hashlib.sha256(b'\x00\x01binary-data').hexdigest()
    assert 'text' not in row['response']['body'] and 'json' not in row['response']['body']


def test_diagnostic_capture_truncates_bodies_prunes_ttl_and_enforces_total_budget(tmp_path):
    root=tmp_path/'diagnostics';root.mkdir()
    expired=root/'expired.diagnostic.jsonl';expired.write_text('{}\n');os.utime(expired,(1,1))
    capture=DiagnosticCapture(root,'api','instance',mode='payload',log_level='DEBUG',
        session='bounded',max_body_bytes=4,max_bytes=1400,ttl_hours=1)
    outcomes=[]
    for _ in range(10):
        outcomes.append(capture.record_http(direction='ingress',method='POST',url='http://test/upload',
            request_headers={'content-type':'text/plain'},request_body=b'abcdefgh',
            response_headers={'content-type':'text/plain'},response_body=b'ok',status_code=200))
    assert not expired.exists() and any(outcomes) and not all(outcomes)
    assert capture.path.stat().st_size<=1400
    row=json.loads(capture.path.read_text().splitlines()[0])
    assert row['request']['body']['captured_bytes']==4
    assert row['request']['body']['truncated'] is True and row['request']['body']['text']=='abcd'


async def test_request_middleware_captures_chunked_bodies_without_changing_delivery(tmp_path,telemetry,monkeypatch):
    capture=DiagnosticCapture(tmp_path/'diagnostics','api','instance',mode='payload',log_level='DEBUG',
        session='session-2',max_body_bytes=1024,max_bytes=1024*1024,ttl_hours=24)
    monkeypatch.setattr(obs,'_DIAGNOSTICS',capture)
    app=FastAPI();app.add_middleware(obs.RequestLoggingMiddleware,service='api')
    @app.post('/echo/{item_id}')
    async def echo(item_id:str,request:Request):
        from fastapi.responses import Response
        return Response(await request.body(),media_type='text/plain')
    chunks=[b'first-',b'second']
    async def body():
        for chunk in chunks:yield chunk
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test') as client:
        response=await client.post('/echo/private?token=secret',content=body(),headers={'content-type':'text/plain'})
    assert response.content==b''.join(chunks)
    row=json.loads(next((tmp_path/'diagnostics').glob('*.diagnostic.jsonl')).read_text())
    assert row['url']=='http://test/echo/{item_id}'
    assert row['request']['body']['text']=='first-second'
    assert row['response']['body']['text']=='first-second'


async def test_httpx_hooks_propagate_trace_and_capture_consumed_stream(tmp_path,telemetry,monkeypatch):
    from fastapi.responses import StreamingResponse
    from sandbox_harness.common.observability.http import httpx_event_hooks
    capture=DiagnosticCapture(tmp_path/'diagnostics','api','instance',mode='payload',log_level='DEBUG',
        session='session-3',max_body_bytes=4096,max_bytes=1024*1024,ttl_hours=24)
    monkeypatch.setattr(obs,'_DIAGNOSTICS',capture)
    app=FastAPI();received={}
    @app.post('/generate')
    async def generate(request:Request):
        received['traceparent']=request.headers.get('traceparent','')
        received['body']=await request.body()
        async def chunks():
            yield b'part-';yield b'two'
        return StreamingResponse(chunks(),media_type='text/plain')
    with obs.operation('test.outbound',turn_id='turn-egress'):
        expected_trace=obs.carrier()['traceparent'].split('-')[1]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='https://provider.test',
                event_hooks=httpx_event_hooks('test-provider',route='/generate')) as client:
            response=await client.post('/generate?token=private',json={'prompt':'hello'})
            assert await response.aread()==b'part-two'
    assert received['body']==b'{"prompt":"hello"}' and expected_trace in received['traceparent']
    records=rows(telemetry)
    started=next(row for row in records if row['event_name']=='http.client.request.started')
    completed=next(row for row in records if row['event_name']=='http.client.request.completed')
    assert started['trace_id']==completed['trace_id']==expected_trace
    assert completed['attributes']['updream.peer_service']=='test-provider'
    assert completed['attributes']['http.route']=='/generate'
    assert completed['attributes']['updream.request_bytes']==len(received['body'])
    assert completed['attributes']['updream.response_bytes']==len(b'part-two')
    diagnostic=json.loads(next((tmp_path/'diagnostics').glob('*.diagnostic.jsonl')).read_text())
    assert diagnostic['direction']=='egress' and diagnostic['url']=='https://provider.test/generate'
    assert diagnostic['request']['body']['json']=={'prompt':'hello'}
    assert diagnostic['response']['body']['text']=='part-two'


async def test_httpx_hooks_close_span_when_transport_fails_before_response(telemetry):
    from sandbox_harness.common.observability.http import observed_async_client
    async def unavailable(request):
        raise httpx.ConnectError('private upstream detail',request=request)
    with obs.operation('test.transport-parent',turn_id='turn-transport'):
        trace_id=obs.carrier()['traceparent'].split('-')[1]
        async with observed_async_client('unavailable-provider',telemetry_route='/generate',
                transport=httpx.MockTransport(unavailable),base_url='https://provider.test') as client:
            with pytest.raises(httpx.ConnectError):await client.post('/generate',content=b'request')
    records=rows(telemetry)
    failed=next(row for row in records if row['event_name']=='http.client.request.failed')
    span=next(row for row in records if row['signal']=='span' and row['event_name']=='HTTP POST')
    assert failed['trace_id']==span['trace_id']==trace_id
    assert failed['attributes']['exception.type']=='ConnectError'
    assert failed['attributes']['updream.request_bytes']==len(b'request')
    assert span['status']=='ERROR'
    assert 'private upstream detail' not in json.dumps(records)


async def test_concurrent_contexts_are_isolated_and_recovery_uses_link(telemetry):
    async def run(identity):
        with obs.operation('test.turn',new_trace=True,turn_id=identity):
            original=obs.carrier()['traceparent'];await asyncio.sleep(.01)
            obs.event('test.midpoint')
            with obs.operation('test.child',parent=obs.remote_context({'traceparent':original})):pass
        with obs.operation('test.recovery',new_trace=True,turn_id=identity):
            obs.add_link(original);obs.event('test.recovered')
    await asyncio.gather(run('turn-a'),run('turn-b'))
    records=rows(telemetry)
    for identity in ('turn-a','turn-b'):
        selected=[r for r in records if r['attributes'].get('updream.turn_id')==identity]
        root=next(r for r in selected if r['signal']=='span' and r['event_name']=='test.turn')
        child=next(r for r in selected if r['signal']=='span' and r['event_name']=='test.child')
        recovery=next(r for r in selected if r['signal']=='span' and r['event_name']=='test.recovery')
        assert child['trace_id']==root['trace_id'] and child['parent_span_id']==root['span_id']
        assert recovery['trace_id']!=root['trace_id'] and recovery['links'][0]['trace_id']==root['trace_id']
    assert not obs._CONTEXT.get()


def test_sensitive_fields_exception_messages_and_library_payloads_are_not_logged(telemetry):
    secret='sk-SUPER_PRIVATE_CREDENTIAL_12345'
    try:
        with obs.operation('test.failure',turn_id='safe'):
            obs.event('test.event',password=secret,prompt='private user content',reason='token='+secret)
            logging.getLogger('httpx').warning('https://user:'+secret+'@host/path?token='+secret)
            raise RuntimeError(secret+' private user content')
    except RuntimeError:pass
    serialized=json.dumps(rows(telemetry))
    assert secret not in serialized and 'private user content' not in serialized and 'password' not in serialized
    failed=next(r for r in rows(telemetry) if r['event_name']=='test.failure.failed')
    assert failed['attributes']['exception.type']=='RuntimeError'
    assert 'test_observability.py' in failed['attributes']['exception.stacktrace']


async def test_http_correlation_headers_and_template_path_do_not_leak_query(telemetry):
    app=FastAPI();app.add_middleware(obs.RequestLoggingMiddleware,service='api')
    @app.post('/items/{item_id}')
    async def handler(item_id:str,request:Request):
        request.state.log_context.update({'turn_id':'turn-http'});obs.event('test.handler')
        from fastapi.responses import JSONResponse
        return JSONResponse({'ok':True},headers={'X-Request-ID':'upstream-id','X-Trace-ID':'untrusted'})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test') as client:
        response=await client.post('/items/private-file?token=VERY_PRIVATE',headers={'traceparent':'malformed','Authorization':'Bearer VERY_PRIVATE','X-Updream-Ingress':'wj'})
    assert response.status_code==200 and len(response.headers['x-trace-id'])==32 and len(response.headers['x-request-id'])==32
    records=rows(telemetry);serialized=json.dumps(records)
    assert 'VERY_PRIVATE' not in serialized and 'private-file' not in serialized
    log=next(r for r in records if r['event_name']=='http.request.completed')
    assert log['attributes']['http.route']=='/items/{item_id}' and log['attributes']['updream.turn_id']=='turn-http'
    assert log['attributes']['updream.ingress']=='wj'
    assert log['trace_id']==response.headers['x-trace-id']


def test_queue_overload_and_disk_failure_do_not_block_business(tmp_path,monkeypatch):
    value=obs.Telemetry('overload',tmp_path,queue_size=2)
    entered=threading.Event();release=threading.Event();original=value.sink.write
    def blocked(records):entered.set();release.wait(2);original(records)
    monkeypatch.setattr(value.sink,'write',blocked)
    try:
        record={'signal':'log','event_name':'test.record','attributes':{}}
        value.put('import',record);assert entered.wait(1)
        start=time.monotonic()
        for _ in range(100):value.put('import',record)
        assert time.monotonic()-start<.1 and value.status()['dropped_records']>0
        release.set();assert value.flush()
        def fail(records):raise OSError('disk full')
        monkeypatch.setattr(value.sink,'write',fail);value.put('import',record);assert value.flush()
        assert value.status()['disk_errors'] and value.worker.is_alive()
        monkeypatch.setattr(value.sink,'write',original);value.put('import',record);assert value.flush()
    finally:release.set();value.close()


def test_metrics_record_bounded_operation_and_health_dimensions(tmp_path,monkeypatch):
    reader=InMemoryMetricReader()
    value=obs.Telemetry('metrics-test',tmp_path,metric_readers=(reader,))
    monkeypatch.setattr(obs,'_PROVIDER',value.provider)
    monkeypatch.setattr(obs,'_TELEMETRY',value)
    try:
        with obs.operation('job.worker.poll',job_id='job-high-cardinality'):
            pass
        value.increment('dropped_records',2)

        metrics={metric.name:metric for resource in reader.get_metrics_data().resource_metrics
            for scope in resource.scope_metrics for metric in scope.metrics}
        assert {'updream.operation.count','updream.operation.duration',
            'updream.telemetry.condition'} <= set(metrics)
        duration=metrics['updream.operation.duration'].data.data_points[0]
        assert dict(duration.attributes)=={
            'operation.name':'job.worker.poll','operation.outcome':'success'}
        health=metrics['updream.telemetry.condition'].data.data_points[0]
        assert dict(health.attributes)=={'telemetry.condition':'dropped_records'}
        assert health.value==2
        assert 'job-high-cardinality' not in json.dumps([
            dict(point.attributes) for metric in metrics.values()
            for point in metric.data.data_points])
        assert value.metric_exporter is None
    finally:
        value.close()


def test_business_metrics_use_fixed_low_cardinality_contract(tmp_path):
    reader=InMemoryMetricReader();value=obs.Telemetry(
        'business-metrics-test',tmp_path,metric_readers=(reader,))
    try:
        value.record_business_metric('updream.turn.queue.duration',125,
            {'outcome':'started'})
        value.record_business_metric('updream.job.stage.count',1,
            {'stage':'submission','outcome':'success','kind':'provider'})
        value.record_business_metric('updream.outbox.backlog',3,
            {'target':'media','state':'waiting_dependency'})
        metrics={metric.name:metric for resource in reader.get_metrics_data().resource_metrics
            for scope in resource.scope_metrics for metric in scope.metrics}
        assert {'updream.turn.queue.duration','updream.job.stage.count',
            'updream.outbox.backlog'}<=set(metrics)
        queue=metrics['updream.turn.queue.duration'].data.data_points[0]
        assert queue.sum==125 and dict(queue.attributes)=={'outcome':'started'}
        count=metrics['updream.job.stage.count'].data.data_points[0]
        assert count.value==1 and dict(count.attributes)=={
            'stage':'submission','outcome':'success','kind':'provider'}
        with pytest.raises(ValueError,match='business_metric_attributes_invalid'):
            value.record_business_metric('updream.turn.queue.duration',1,
                {'turn_id':'high-cardinality'})
        with pytest.raises(ValueError,match='business_metric_name_invalid'):
            value.record_business_metric('updream.private.metric',1,{})
    finally:value.close()


async def test_domain_receipt_retention_reaches_every_authority_with_real_metrics(tmp_path,monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from sandbox_harness.services.platform_worker.platform_service import PlatformWorker

    reader=InMemoryMetricReader()
    telemetry=obs.Telemetry('receipt-retention-test',tmp_path,metric_readers=(reader,))
    monkeypatch.setattr(obs,'_TELEMETRY',telemetry)
    called=[]
    class Handoff:
        def __init__(self,name):self.name=name
        async def prune_receipts(self,**kwargs):
            called.append(self.name)
            return {'outbox':1,'inbox':2,'outbox_remaining':3,'inbox_remaining':4}
    worker=object.__new__(PlatformWorker)
    worker.settings=SimpleNamespace(domain_inbox_retention_days=30,
        domain_outbox_retention_days=7,domain_receipt_retention_batch_size=10,
        domain_receipt_backlog_warning_rows=100,domain_receipt_retention_scan_seconds=1)
    worker.store=SimpleNamespace(**{name:SimpleNamespace(handoff=Handoff(name))
        for name in ('accounts','core','media','sites')})
    worker.stop_event=asyncio.Event()
    async def finish(_):worker.stop_event.set()
    worker._wait=finish
    try:
        await worker._domain_receipt_retention()
        assert called==['accounts','core','media','sites']
        metrics={metric.name:metric for resource in reader.get_metrics_data().resource_metrics
            for scope in resource.scope_metrics for metric in scope.metrics}
        points=metrics['updream.domain_receipt.rows'].data.data_points
        assert {(point.attributes['authority'],point.attributes['kind']) for point in points}=={
            (name,kind) for name in called for kind in ('outbox','inbox')}
    finally:telemetry.close()


def test_retention_is_bounded_and_does_not_remove_other_files(tmp_path):
    sink=obs.JsonSink(tmp_path,'test','one',max_bytes=2048,days=7,segment_bytes=512)
    other=tmp_path/'user.txt';other.write_text('keep')
    old=tmp_path/'old.telemetry.jsonl';old.write_text('{}\n');os.utime(old,(1,1))
    for i in range(20):sink.write([{'event_name':'test.record','body':'x'*300,'index':i}])
    assert sum(p.stat().st_size for p in tmp_path.glob('*.telemetry.jsonl'))<=2048
    assert not old.exists() and other.read_text()=='keep'


def test_json_sink_recovers_when_log_directory_is_removed_after_start(tmp_path):
    root=tmp_path/'logs';sink=obs.JsonSink(root,'api','instance')
    sink.write([{'event_name':'before'}]);shutil.rmtree(root)
    assert sink.write([{'event_name':'after'}]) is True
    assert json.loads(sink.path.read_text())['event_name']=='after'


def test_otlp_exports_all_signals_and_ingest_checks_business_scope(telemetry,monkeypatch):
    captured=[];authorizations=[]
    class Handler(BaseHTTPRequestHandler):
        status=200
        def do_POST(self):
            authorizations.append(self.headers.get('Authorization'))
            captured.append((self.path,self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(self.status);self.end_headers()
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    try:
        monkeypatch.setenv('OTEL_EXPORTER_OTLP_HEADERS','Authorization=Bearer%20test-observability')
        telemetry.set_remote('http://127.0.0.1:'+str(server.server_port)+'/v1',obs.export_headers())
        with obs.operation('runtime.execution',turn_id='turn-1',thread_id='thread-1',sandbox_id='box-1'):
            obs.event('runtime.finished')
        assert telemetry.flush(5)
        assert telemetry.force_flush_metrics(5)
        assert {p for p,_ in captured}=={'/v1/logs','/v1/traces','/v1/metrics'}
        assert set(authorizations)=={'Bearer test-observability'}
        claims=SimpleNamespace(turn_id='turn-1',thread_id='thread-1',sandbox_id='box-1')
        for path,data in captured:
            if path.endswith('/metrics'):
                parsed_metrics=ExportMetricsServiceRequest();parsed_metrics.ParseFromString(data)
                names={metric.name for resource in parsed_metrics.resource_metrics
                    for scope in resource.scope_metrics for metric in scope.metrics}
                assert {'updream.operation.count','updream.operation.duration'} <= names
                continue
            decoded=decode_otlp(path.rsplit('/',1)[-1],data,claims)
            assert decoded
            with pytest.raises(ValueError,match='scope_mismatch'):
                decode_otlp(path.rsplit('/',1)[-1],data,SimpleNamespace(turn_id='other',thread_id='thread-1',sandbox_id='box-1'))
        payload=next(data for path,data in captured if path.endswith('/logs'))
        parsed=ExportLogsServiceRequest();parsed.ParseFromString(payload)
        assert parsed.resource_logs[0].scope_logs[0].log_records[0].trace_id
        Handler.status=400
        obs.event('test.export_unavailable');assert telemetry.flush(5)
        assert telemetry.status()['export_failures']>0 and telemetry.worker.is_alive()
        Handler.status=200;obs.event('test.export_recovered');assert telemetry.flush(5)
    finally:server.shutdown();server.server_close()


def test_timeline_deduplicates_imported_logs_and_spans(telemetry):
    with obs.operation('test.query',turn_id='turn-query'):obs.event('test.record')
    original=rows(telemetry)
    for record in original:telemetry.put('import',record)
    assert telemetry.flush()
    selected,malformed=query(telemetry.sink.root,{'turn_id':'turn-query'})
    assert len(selected)==len(original) and malformed==0


async def test_gateway_receiver_requires_scope_and_does_not_consume_model_budget(telemetry,tmp_path,monkeypatch):
    import sandbox_harness.services.sandbox_gateway.gateway as gateway
    from sandbox_harness.common.security.capability import (CapabilityCodec)
    from sandbox_harness.common.configuration.config import (Settings)
    from sandbox_harness.common.contracts.domain import (Harness)
    keys=[]
    class Redis:
        async def exists(self,key):return 0
        async def eval(self,script,count,*values):keys.extend(values[:count]);return 1
        async def ping(self):return True
        async def aclose(self):pass
    monkeypatch.setattr(gateway.Redis,'from_url',lambda *a,**kw:Redis())
    settings=Settings(backend='fake',data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'db'),gateway_signing_key='test-key'*8)
    app=gateway.create_gateway(settings)
    token,_=CapabilityCodec(settings.gateway_signing_key).issue(thread_id='thread',turn_id='turn',sandbox_id='box',
        harness=Harness.CODEX,model='model',routes=['/v1/telemetry'],ttl_seconds=60,max_requests=1,max_public_requests=1,token_budget=1)
    message=ExportLogsServiceRequest();record=message.resource_logs.add().scope_logs.add().log_records.add()
    record.event_name='runtime.test';record.body.string_value='runtime.test'
    for key,value in {'updream.turn_id':'turn','updream.thread_id':'thread','updream.sandbox_id':'box'}.items():
        attribute=record.attributes.add();attribute.key=key;attribute.value.string_value=value
    await app.state.store.initialize()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test') as client:
            assert (await client.post('/v1/telemetry/logs',content=message.SerializeToString())).status_code==401
            headers={'Authorization':'Bearer '+token,'Content-Type':'application/x-protobuf'}
            assert (await client.post('/v1/telemetry/logs',headers=headers,content=message.SerializeToString())).status_code==200
            record.attributes[0].value.string_value='other-turn'
            assert (await client.post('/v1/telemetry/logs',headers=headers,content=message.SerializeToString())).status_code==422
            record.attributes[0].value.string_value='turn'
            with monkeypatch.context() as patch:
                patch.setattr(telemetry,'put',lambda *args:False)
                overloaded=await client.post('/v1/telemetry/logs',headers=headers,content=message.SerializeToString())
                assert overloaded.status_code==503
                from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceResponse
                receipt=ExportLogsServiceResponse();receipt.ParseFromString(overloaded.content)
                assert receipt.partial_success.rejected_log_records==1
    finally:await app.state.store.close()
    assert keys and all('telemetry:rate:' in key for key in keys)
    imported=next(row for row in rows(telemetry) if row['event_name']=='runtime.test')
    assert imported['attributes']['updream.origin']=='sandbox_reported'


async def test_gateway_relays_validated_runtime_metrics_with_platform_identity(telemetry,tmp_path,monkeypatch):
    import sandbox_harness.services.sandbox_gateway.gateway as gateway
    from sandbox_harness.common.security.capability import CapabilityCodec
    from sandbox_harness.common.configuration.config import Settings
    from sandbox_harness.common.contracts.domain import Harness
    class Redis:
        async def exists(self,key):return 0
        async def eval(self,script,count,*values):return 1
        async def ping(self):return True
        async def aclose(self):pass
    forwarded=[]
    async def relay(settings,data):forwarded.append(data);return b''
    monkeypatch.setattr(gateway.Redis,'from_url',lambda *args,**kwargs:Redis())
    monkeypatch.setattr(gateway,'forward_sandbox_metrics',relay)
    settings=Settings(backend='fake',data_root=tmp_path,
        database_url='sqlite+aiosqlite:///'+str(tmp_path/'metrics.db'),
        gateway_signing_key='test-key'*8,runtime_metrics_enabled=True)
    app=gateway.create_gateway(settings)
    token,_=CapabilityCodec(settings.gateway_signing_key).issue(thread_id='thread',turn_id='turn',
        sandbox_id='sandbox',harness=Harness.CODEX,model='model',routes=['/v1/telemetry'],
        ttl_seconds=60,max_requests=1,max_public_requests=1,token_budget=1)
    await app.state.store.initialize()
    try:
        headers={'Authorization':'Bearer '+token,'Content-Type':'application/x-protobuf'}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test') as client:
            payload=runtime_metrics_request().SerializeToString()
            response=await client.post('/v1/telemetry/metrics',headers=headers,content=payload)
            assert response.status_code==200 and forwarded==[payload]
            invalid=runtime_metrics_request('provider.private').SerializeToString()
            assert (await client.post('/v1/telemetry/metrics',headers=headers,
                content=invalid)).status_code==422
    finally:await app.state.store.close()


async def test_sandbox_metrics_forwarder_replaces_sandbox_authorization(tmp_path,monkeypatch):
    import sandbox_harness.services.sandbox_gateway.gateway as gateway
    from sandbox_harness.common.configuration.config import Settings
    captured={}
    class Response:
        content=b'collector-receipt'
        def raise_for_status(self):pass
    class Client:
        def __init__(self,**kwargs):captured['client']=kwargs
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,url,**kwargs):captured.update(url=url,**kwargs);return Response()
    monkeypatch.setenv('OTEL_EXPORTER_OTLP_ENDPOINT','http://collector:4318')
    monkeypatch.setenv('OTEL_EXPORTER_OTLP_HEADERS','Authorization=Bearer%20platform-identity')
    monkeypatch.setattr(gateway.httpx,'AsyncClient',Client)
    result=await gateway.forward_sandbox_metrics(Settings(data_root=tmp_path),b'metrics')
    assert result==b'collector-receipt'
    assert captured['url']=='http://collector:4318/v1/metrics'
    headers={key.lower():value for key,value in captured['headers'].items()}
    assert headers['authorization']=='Bearer platform-identity'
    assert headers['content-type']=='application/x-protobuf'
    assert captured['content']==b'metrics' and captured['client']['trust_env'] is False


async def test_trace_context_is_durable_and_stale_owner_cannot_replace_it(tmp_path,telemetry):
    from test_support.legacy_store import (Store)
    from test_second_review import seed
    store=Store('sqlite+aiosqlite:///'+str(tmp_path/'trace.db'));await store.initialize()
    try:
        _,turn,_=await seed(store)
        old=await store.claim_turn(turn.id,'old',30)
        with obs.operation('test.owner.old',turn_id=turn.id):
            previous=obs.carrier()['traceparent']
            await store.record_turn_trace(turn.id,previous,'old',old.recovery_generation)
        await store.release_turn_lease(turn.id,'old',old.recovery_generation)
        new=await store.claim_turn(turn.id,'new',30)
        assert new.last_traceparent==previous
        with pytest.raises(RuntimeError,match='stale_turn_lease'):
            await store.record_turn_trace(turn.id,'invalid','old',old.recovery_generation)
        assert (await store.get_turn(turn.id)).last_traceparent==previous
    finally:await store.close()


def test_request_timeline_expands_to_turn_and_skips_corrupt_lines(tmp_path,monkeypatch,capsys):
    from sandbox_harness.tools.log_query import (main)
    records=[{'signal':'log','timestamp':'2026-11-10T00:00:00+00:00','event_name':'turn.accepted','event_id':'a','resource':{},'attributes':{'updream.request_id':'request-a','updream.turn_id':'turn-a'}},
        {'signal':'log','timestamp':'2026-11-10T00:00:01+00:00','event_name':'runtime.finished','event_id':'b','resource':{},'attributes':{'updream.request_id':'different','updream.turn_id':'turn-a'}}]
    (tmp_path/'test.telemetry.jsonl').write_text('\n'.join(json.dumps(row) for row in records)+'\n[]\npartial-json\n')
    monkeypatch.setattr('sys.argv',['logs','--log-dir',str(tmp_path),'--request','request-a','--json'])
    main();result=json.loads(capsys.readouterr().out)
    assert len(result['records'])==2 and result['malformed_lines']==2


def test_log_query_supports_worker_and_external_execution_identifiers(tmp_path):
    records=[{'signal':'log','timestamp':'2026-11-10T00:00:00+00:00',
        'event_name':'job.submission.accepted','event_id':'job-event','resource':{},
        'attributes':{'updream.job_id':'job-1','updream.execution_id':'execution-1',
            'updream.allocation_id':'allocation-1','updream.provider_job_id':'provider-1'}}]
    (tmp_path/'worker.telemetry.jsonl').write_text(json.dumps(records[0])+'\n')
    for key,value in [('job_id','job-1'),('execution_id','execution-1'),
            ('allocation_id','allocation-1'),('provider_job_id','provider-1')]:
        selected,malformed=query(tmp_path,{key:value})
        assert malformed==0 and [row['event_name'] for row in selected]==['job.submission.accepted']


async def test_shutdown_does_not_start_queued_successor(tmp_path,monkeypatch):
    from sandbox_harness.common.execution.turn_broker import (Broker)
    from test_support.legacy_store import (Store)
    from sandbox_harness.common.configuration.config import (Settings)
    from sandbox_harness.common.storage.objects import (ObjectStore)
    from sandbox_harness.common.sandbox.pool import (SandboxPool)
    from sandbox_harness.common.sandbox.sandbox import (FakeSandboxBackend)
    from sandbox_harness.common.catalog.catalog import (HarnessCatalog)
    from sandbox_harness.common.contracts.domain import (Harness, TurnState)
    from test_second_review import seed
    from test_broker import Runtime
    store=Store('sqlite+aiosqlite:///'+str(tmp_path/'close.db'));await store.initialize()
    pool=SandboxPool(FakeSandboxBackend(),{h:'' for h in Harness},{h:0 for h in Harness})
    broker=Broker(Settings(backend='fake',data_root=tmp_path,gateway_url='http://127.0.0.1:9'),store,ObjectStore(tmp_path/'objects'),pool,Runtime(),HarnessCatalog())
    try:
        _,first,second=await seed(store)
        original=broker._state
        async def state(turn_id,target,**kwargs):
            result=await original(turn_id,target,**kwargs)
            if turn_id==first.id and target==TurnState.COMPLETED:broker.closing=True
            return result
        monkeypatch.setattr(broker,'_state',state)
        broker._schedule(first.id)
        async with asyncio.timeout(5):
            while first.id in broker.tasks:await asyncio.sleep(.01)
        assert (await store.get_turn(second.id)).state==TurnState.QUEUED
        assert second.id not in broker.tasks
        await broker.close()
        assert not broker.heartbeats
        assert second.id in {turn.id for turn in await store.recoverable_turns()}
    finally:await broker.close();await pool.close();await store.close()


def test_source_tool_timing_pairs_ids_and_interrupts_unfinished_tools(telemetry):
    tools=obs.ToolObservations()
    with obs.operation('runtime.execution',turn_id='turn-tool'):
        tools.observe('tool_started',{'tool_use_id':'tool-1','name':'Bash','detail':{'command':'PRIVATE_COMMAND'}},'execution-1')
        time.sleep(.02)
        tools.observe('tool_finished',{'tool_use_id':'tool-1','is_error':False},'execution-1')
        tools.observe('tool_started',{'tool_use_id':'tool-2','name':'Read'},'execution-1')
        tools.close()
    records=rows(telemetry)
    first=next(row for row in records if row['event_name']=='runtime.tool.finished' and row['attributes']['updream.tool_id']=='tool-1')
    second=next(row for row in records if row['event_name']=='runtime.tool.finished' and row['attributes']['updream.tool_id']=='tool-2')
    assert first['attributes']['updream.duration_ms']>=20 and first['attributes']['updream.outcome']=='success'
    assert second['attributes']['updream.outcome']=='interrupted'
    assert 'PRIVATE_COMMAND' not in json.dumps(records)


async def test_revoke_audit_uses_authenticated_business_ids_and_propagated_trace(telemetry,tmp_path,monkeypatch):
    import sandbox_harness.services.sandbox_gateway.gateway as gateway
    from sandbox_harness.common.configuration.config import (Settings)
    class Redis:
        async def set(self,*args,**kwargs):pass
        async def ping(self):return True
        async def aclose(self):pass
    monkeypatch.setattr(gateway.Redis,'from_url',lambda *a,**kw:Redis())
    settings=Settings(backend='fake',data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'revoke.db'))
    app=gateway.create_gateway(settings);turn_id='a'*32
    await app.state.store.initialize()
    try:
        with obs.operation('test.cleanup',turn_id=turn_id):
            headers={**obs.carrier(),'X-Sandbox-Harness-Control':settings.gateway_control_key,
                'X-Updream-Turn-ID':turn_id,'X-Updream-Thread-ID':'b'*32,'X-Updream-Sandbox-ID':'c'*32}
            expected_trace=headers['traceparent'].split('-')[1]
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://test') as client:
                assert (await client.post('/internal/revoke/private-nonce',headers=headers)).status_code==200
                assert (await client.post('/internal/revoke/private-nonce',headers={'X-Updream-Turn-ID':'d'*32})).status_code==403
    finally:await app.state.store.close()
    records=rows(telemetry)
    revoke=next(row for row in records if row['event_name']=='capability.revoked')
    assert revoke['trace_id']==expected_trace and revoke['attributes']['updream.turn_id']==turn_id
    assert 'private-nonce' not in json.dumps(records) and settings.gateway_control_key not in json.dumps(records)


def test_retention_prunes_expired_segments_even_without_new_events(tmp_path):
    old=tmp_path/'expired.telemetry.jsonl';old.write_text('{}\n');os.utime(old,(1,1))
    value=obs.Telemetry('idle',tmp_path)
    try:
        value.last_prune=0
        deadline=time.monotonic()+2
        while old.exists() and time.monotonic()<deadline:time.sleep(.02)
        assert not old.exists() and value.status()['disk_errors']==0
    finally:value.close()


def test_authenticated_telemetry_claims_fill_missing_business_identity():
    from types import SimpleNamespace
    from sandbox_harness.common.observability.telemetry_ingest import (claim_attributes)
    claims=SimpleNamespace(turn_id='turn',thread_id='thread',sandbox_id='sandbox')
    value=claim_attributes(claims,{})
    assert value['updream.turn_id']=='turn' and value['updream.thread_id']=='thread'
    assert value['updream.sandbox_id']=='sandbox'
    matching=claim_attributes(claims,{'updream.turn_id':'turn'})
    assert matching['updream.thread_id']=='thread'
    with pytest.raises(ValueError,match='scope_mismatch'):
        claim_attributes(claims,{'updream.thread_id':'other'})
    empty=claim_attributes(SimpleNamespace(turn_id='',thread_id='',sandbox_id=''),{})
    assert not any(key in empty for key in ('updream.turn_id','updream.thread_id','updream.sandbox_id'))


def test_related_log_query_scans_each_file_once_and_retains_missing_ids(tmp_path,monkeypatch):
    from sandbox_harness.tools.log_query import (query)
    records=[
        {'signal':'log','timestamp':'2026-01-01T00:00:00Z','event_name':'a',
            'attributes':{'updream.request_id':'request','updream.turn_id':'turn'}},
        {'signal':'log','timestamp':'2026-01-01T00:00:01Z','event_name':'b',
            'attributes':{'updream.turn_id':'turn'}},
        {'signal':'log','timestamp':'2026-01-01T00:00:02Z','event_name':'c',
            'attributes':{'updream.turn_id':'turn'}},
    ]
    for index in range(2):
        (tmp_path/f'{index}.telemetry.jsonl').write_text('\n'.join(
            json.dumps(row) for row in records[index::2])+'\n')
    original=Path.open;counts={}
    def counted(path,*args,**kwargs):
        counts[str(path)]=counts.get(str(path),0)+1
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'open',counted)
    rows,malformed=query(tmp_path,{'request_id':'request'},related=True,limit=10)
    assert malformed==0 and [row['event_name'] for row in rows]==['a','b','c']
    assert counts and all(value==1 for value in counts.values())


@pytest.mark.parametrize("target_index",[0,10025,20050])
def test_related_log_query_keeps_target_across_large_archive(tmp_path,target_index):
    paths=[tmp_path/"first.telemetry.jsonl",tmp_path/"second.telemetry.jsonl"]
    streams=[path.open("w") for path in paths]
    try:
        for index in range(20051):
            attrs={"updream.turn_id":"target-turn" if index==target_index else f"turn-{index}"}
            if index==target_index:attrs["updream.request_id"]="target-request"
            row={"signal":"log","timestamp":f"2026-01-01T00:{index//60%60:02d}:{index%60:02d}Z",
                "event_name":f"event.{index}","attributes":attrs}
            streams[index%2].write(json.dumps(row)+"\n")
    finally:
        for stream in streams:stream.close()
    rows,malformed=query(tmp_path,{"request_id":"target-request"},related=True,limit=10)
    assert malformed==0 and any(row["event_name"]==f"event.{target_index}" for row in rows)


async def test_reused_runtime_configuration_logs_the_new_turn_not_the_previous_one(telemetry,tmp_path,monkeypatch):
    import sandbox_runtime.app as runtime
    # In-process /configure rewrites the Runtime environment, including Turn identity.
    monkeypatch.setattr(os, 'environ', os.environ.copy())
    monkeypatch.setattr(runtime,'WORKSPACE',tmp_path/'workspace');monkeypatch.setattr(runtime,'RUN',tmp_path/'run')
    monkeypatch.setattr(runtime,'OUTPUTS',tmp_path/'workspace/outputs')
    remotes=[]
    monkeypatch.setattr(telemetry,'set_remote',lambda *args,**kwargs:remotes.append((args,kwargs)))
    app=runtime.create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app),base_url='http://runtime') as client:
        for index,turn_id in enumerate(('a'*32,'b'*32)):
            response=await client.post('/v1/configure',json={'capability_token':'x'*32,'gateway_url':'http://gateway:28600',
                'harness':'codex','model':'model','proxy_url':'http://172.31.0.1:28601','thread_id':'c'*32,
                'turn_id':turn_id,'sandbox_id':'d'*32,'telemetry_metrics_enabled':bool(index)})
            assert response.status_code==200
    logs=[row for row in rows(telemetry) if row['event_name']=='http.request.completed' and row['attributes']['http.route']=='/v1/configure']
    assert [row['attributes']['updream.turn_id'] for row in logs]==['a'*32,'b'*32]
    assert [value[1] for value in remotes]==[{'metrics':False},{'metrics':True}]


@pytest.mark.parametrize(('code','status','origin'),[
    ('model_request_too_large',413,'infrastructure'),
    ('model_request_body_timeout',408,'infrastructure'),
    ('model_request_invalid',422,'program'),
    ('',413,'provider'),
])
def test_local_model_ingress_failure_origin_preserves_upstream_distinction(code,status,origin):
    assert obs.failure_origin(code,status)==origin


def test_cli_metrics_use_only_registered_names_and_codes(telemetry):
    tools=obs.ToolObservations()
    tools.observe("tool_started",{"tool_use_id":"tool-cli","name":"commandExecution",
        "detail":{"command":"/bin/bash -lc 'sandbox-job catalog PRIVATE_ARGUMENT'"}},"execution")
    tools.observe("tool_finished",{"tool_use_id":"tool-cli","is_error":True,
        "error_code":"tool_timeout","result":{"stderr":"PRIVATE_BODY"}},"execution")
    records=rows(telemetry)
    finished=next(r for r in records if r["event_name"]=="runtime.tool.finished")
    assert finished["attributes"]["updream.operation"]=="job"
    assert finished["attributes"]["updream.error_code"]=="tool_timeout"
    assert finished["attributes"]["updream.outcome"]=="failed"
    assert "PRIVATE_" not in json.dumps(records)
