import json

from sandbox_runtime.adapters import control_user_message, normalize, normalize_error_code
from sandbox_runtime.adapters import command


def test_runtime_error_codes_normalize_structured_rate_limits_and_unknown_values():
    assert normalize_error_code({"responseTooManyFailedAttempts": {"httpStatusCode": 429}}) == "model_rate_limited"
    assert normalize_error_code({"message":'API Error: 429 {"detail":"model_token_budget_exhausted"}',
        "httpStatusCode":429}) == "model_token_budget_exhausted"
    assert normalize_error_code("provider_service_unavailable") == "provider_service_unavailable"
    assert normalize_error_code({"unexpected": {"detail": "private upstream body"}}) == "harness_failed"


def test_codex_config_enables_native_compaction_without_overriding_other_harnesses(tmp_path,monkeypatch):
    token=tmp_path/'token';token.write_text('secret')
    monkeypatch.setenv('HARNESS_GATEWAY_URL','http://gateway')
    monkeypatch.setenv('HARNESS_CAPABILITY_TOKEN_FILE',str(token))
    monkeypatch.setenv('HARNESS_COMPACT_TOKEN_LIMIT','100000')
    monkeypatch.setenv('HARNESS_POST_TURN_COMPACT_PERCENT','60')
    monkeypatch.setenv('PATH','/workspace/state/home/.local/bin:/usr/bin')
    monkeypatch.setenv('BASH_ENV','/workspace/state/home/.sandbox-harness-env')
    monkeypatch.chdir(tmp_path)
    codex=command('codex','gpt-5.6')
    config=(tmp_path/'workspace/state/codex/config.toml')
    if not config.exists():config=__import__('pathlib').Path(codex.environment['CODEX_HOME'])/'config.toml'
    text=config.read_text()
    assert 'multi_agent = true' in text and 'multi_agent_v2 = true' in text
    assert 'model_auto_compact_token_limit = 100000' in text
    assert 'model_auto_compact_token_limit_scope = "total"' in text
    assert 'model_post_turn_compact_threshold_percent = 60' in text
    assert 'remote_compaction = "unsupported"' in text
    assert 'ignore_default_excludes = false' in text
    assert 'experimental_use_profile = false' in text
    assert ('set = { PATH = "/workspace/state/home/.local/bin:/usr/bin", '
        'BASH_ENV = "/workspace/state/home/.sandbox-harness-env", '
        f'HARNESS_CAPABILITY_TOKEN_FILE = "{token}" }}') in text
    for harness in ('claude','deepseek'):
        selected=command(harness,'model')
        assert 'HARNESS_COMPACT_TOKEN_LIMIT' not in selected.environment


def test_claude_partial_text_and_final_snapshot_normalization():
    partial = normalize("claude", json.dumps({
        "type": "stream_event",
        "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hello"}},
    }))
    snapshot = normalize("claude", json.dumps({
        "type": "assistant",
        "session_id": "native-session",
        "message": {"content": [{"type": "text", "text": "hello world"}]},
    }))

    assert partial == {"kind": "text_delta", "payload": {"text": "hello"}}
    assert snapshot["payload"] == {"text": "hello world", "snapshot": True, "thread_id": "native-session"}


def test_claude_non_public_protocol_frames_are_not_transcript_steps():
    assert normalize("claude", json.dumps({
        "type": "stream_event",
        "event": {"type": "message_start", "message": {}},
    })) is None


def test_claude_streamed_tool_input_is_emitted_once_with_complete_arguments():
    state = {}
    frames = [
        {"type":"stream_event","event":{"type":"content_block_start","index":1,
            "content_block":{"type":"tool_use","id":"tool-1","name":"Bash","input":{}}}},
        {"type":"stream_event","event":{"type":"content_block_delta","index":1,
            "delta":{"type":"input_json_delta","partial_json":"{\"command\":\"pwd\","}}},
        {"type":"stream_event","event":{"type":"content_block_delta","index":1,
            "delta":{"type":"input_json_delta","partial_json":"\"description\":\"Inspect workspace\"}"}}},
        {"type":"stream_event","event":{"type":"content_block_stop","index":1}},
    ]
    events = [normalize("claude", json.dumps(frame), state) for frame in frames]
    assert events[:3] == [None, None, None]
    assert events[3] == {"kind":"tool_started","payload":{"name":"Bash","tool_use_id":"tool-1",
        "detail":{"command":"pwd","description":"Inspect workspace"}}}


def test_codex_agent_message_and_thread_are_normalized():
    thread = normalize("codex", json.dumps({"type": "thread.started", "thread_id": "thread-1"}))
    message = normalize("codex", json.dumps({
        "type": "item.completed",
        "item": {"type": "agent_message", "text": "done"},
    }))

    assert thread["payload"]["thread_id"] == "thread-1"
    assert message == {"kind": "text_delta", "payload": {"text": "done", "snapshot": True}}


def test_codex_and_deepseek_tool_ids_are_stable():
    codex = normalize("codex", json.dumps({
        "type": "item.completed",
        "item": {"id": "item-1", "type": "command_execution", "exit_code": 0},
    }))
    deepseek = normalize("deepseek", json.dumps({
        "type": "deepseek.notification",
        "event": {"method": "session.event", "payload": {"event": {
            "type": "tool/result",
            "data": {"message": {"toolCallId": "call-1", "isError": False}},
        }}},
    }))

    assert codex["payload"]["tool_use_id"] == "item-1"
    assert deepseek["payload"]["tool_use_id"] == "call-1"


def test_deepseek_assistant_messages_stream_and_repeated_snapshots_are_deduplicated():
    state = {}
    frame = {"type": "deepseek.notification", "event": {
        "method": "session.event", "payload": {"event": {
            "type": "assistant/message", "data": {"message": {
                "id": "message-1", "content": [{"type": "text", "text": "正在分析"}],
            }},
        }},
    }}

    assert normalize("deepseek", json.dumps(frame), state) == {
        "kind": "text_delta", "payload": {"text": "正在分析"},
    }
    assert normalize("deepseek", json.dumps(frame), state) is None
    frame["event"]["payload"]["event"]["data"]["message"]["content"][0]["text"] = "正在分析，继续处理"
    assert normalize("deepseek", json.dumps(frame), state) == {
        "kind": "text_delta", "payload": {"text": "，继续处理"},
    }


def test_deepseek_final_response_is_a_snapshot_fallback():
    assert normalize("deepseek", json.dumps({
        "type": "assistant_delta", "text": "最终回答", "snapshot": True,
    })) == {"kind": "text_delta", "payload": {"text": "最终回答", "snapshot": True}}


def test_codex_app_server_events_and_control_inputs_are_normalized():
    control = json.loads(control_user_message("追加要求"))
    assert control["type"] == "input" and control["message"] == "追加要求" and len(control["id"]) == 32
    delta = normalize("codex", json.dumps({"method":"item/agentMessage/delta","params":{"itemId":"m","delta":"hello"}}))
    started = normalize("codex", json.dumps({"method":"item/started","params":{"item":{"id":"t","type":"commandExecution","command":"pwd"}}}))
    finished = normalize("codex", json.dumps({"method":"item/completed","params":{"item":{"id":"t","type":"commandExecution","status":"completed"}}}))
    assert delta == {"kind":"text_delta","payload":{"text":"hello"}}
    assert started["kind"] == "tool_started" and started["payload"]["tool_use_id"] == "t"
    assert finished["kind"] == "tool_finished" and finished["payload"]["tool_use_id"] == "t"


def test_terminal_protocol_events_preserve_failure_instead_of_claiming_success():
    for harness, frame in [
        ('codex', {'method':'turn/completed','params':{'turn':{'status':'failed','error':{'message':'503'}}}}),
        ('codex', {'type':'harness.input.completed','status':'failed','input_ids':['a']}),
        ('claude', {'type':'result','subtype':'error_during_execution','is_error':True}),
    ]:
        assert normalize(harness, json.dumps(frame))['payload']['is_error'] is True


def test_structured_model_error_priority_and_no_guessing():
    for native,code in [
        ("contextWindowExceeded","model_context_exceeded"),
        ({"responseTooManyFailedAttempts":{"httpStatusCode":503}},"model_service_overloaded"),
        ({"responseTooManyFailedAttempts":{}},"model_response_failed"),
        ({"responseStreamDisconnected":{"httpStatusCode":None}},"model_stream_incomplete"),
        ({"httpConnectionFailed":{"httpStatusCode":"413"}},"model_request_too_large"),
        ({"unknown":{"httpStatusCode":403}},"harness_failed"),
        ({"httpStatusCode":429,"detail":"model_token_budget_exhausted"},"model_token_budget_exhausted"),
    ]:
        assert normalize_error_code(native)==code


def test_conversation_title_stream_splits_at_every_boundary():
    from sandbox_runtime.adapters import ConversationTitle
    text="<vela-title>城市夜跑海报设计</vela-title>\n已完成。"
    for pos in range(len(text)+1):
        parser=ConversationTitle()
        parts=[parser.split(chunk) for chunk in (text[:pos],text[pos:])]
        assert ''.join(t for t,_ in parts)=="城市夜跑海报设计"
        assert ''.join(body for _,body in parts)=="已完成。"
    parser=ConversationTitle()
    assert parser.split("普通正文")==("", "普通正文")
    assert parser.split(text)==("",text)
    parser=ConversationTitle()
    assert parser.split("<v")==("", "")
    assert parser.split("ideo>")==("", "<video>")


def test_native_agent_lifecycle_drops_private_content():
    claude = {'type': 'system', 'subtype': 'task_progress', 'task_id': 'w',
              'workflow_progress': [{'type': 'workflow_agent', 'index': 1,
                                     'state': 'done', 'promptPreview': 'private'}]}
    codex = {'method': 'item/completed', 'params': {'item': {'type': 'collabAgentToolCall',
             'tool': 'wait', 'receiverThreadIds': ['child'], 'agentsStates': {
                 'child': {'status': 'completed', 'message': 'private'}}}}}
    deepseek = {'type': 'deepseek.notification', 'event': {'method': 'subagent.started',
                'payload': {'childSessionId': 'child', 'prompt': 'private'}}}
    for harness, raw in [('claude', claude), ('codex', codex), ('deepseek', deepseek)]:
        event = normalize(harness, json.dumps(raw))
        assert event['kind'] == 'tool_output' and 'private' not in json.dumps(event)
        assert event['payload']['tool_use_id']
    assert normalize('codex', json.dumps(codex))['payload']['event']['native_agents'][0]['state'] == 'completed'
    start = normalize('deepseek', json.dumps(deepseek))
    deepseek['event']['method'] = 'subagent.finished'
    end = normalize('deepseek', json.dumps(deepseek))
    assert start['payload']['tool_use_id'] != end['payload']['tool_use_id']


def test_codex_v2_activity_kind_not_item_completion_drives_agent_state():
    for kind, expected in [('started','running'), ('interacted','running'),
                           ('completed','completed'), ('interrupted','cancelled')]:
        item = {'type': 'subAgentActivity', 'agentThreadId': 'child', 'kind': kind,
                'agentPath': '/private-name', 'completedAtMs': 123}
        event = normalize('codex', json.dumps({'method':'item/completed', 'params':{'item':item}}))
        assert event['payload']['event']['native_agents'] == [{'id':'child','state':expected}]
        assert 'private-name' not in json.dumps(event)


def test_claude_child_messages_do_not_enter_parent_transcript():
    from sandbox_runtime.adapters import normalize_many, starts_assistant_message
    state = {'assistant_message_id':'parent'}
    for child in [{'type':'stream_event','event':{'type':'message_start','message':{'id':'child'}}},
                  {'type':'assistant','message':{'content':[{'type':'text','text':'child'}]}},
                  {'type':'user','message':{'content':[{'type':'tool_result','content':'child'}]*2}}]:
        child['parent_tool_use_id'] = 'tool'
        assert not starts_assistant_message('claude', child, state)
        assert normalize_many('claude', json.dumps(child), state) == []
    assert state == {'assistant_message_id':'parent'}


def test_claude_agent_tool_and_task_use_same_branch():
    from sandbox_runtime.adapters import normalize_many
    state = {}
    def convert(event):
        return normalize_many('claude', json.dumps(event), state)[-1]['payload']['event']
    start = convert({'type':'tool_started','id':'tool1','name':'Agent'})
    notification = convert({'type':'system','subtype':'task_started','task_type':'local_agent',
                            'tool_use_id':'tool1','task_id':'task1'})
    finish = convert({'type':'user','message':{'content':[{'type':'tool_result','tool_use_id':'tool1'}]}})
    assert start['task_id'] == notification['task_id'] == finish['task_id'] == 'tool1'
    assert start['status'] == 'running' and finish['status'] == 'completed'
