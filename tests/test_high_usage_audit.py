import json

from tools.high_usage_audit import analyze


def test_diagnostics_are_scoped_to_execution_and_do_not_emit_identifiers():
    rows=[('private-turn',job,n,'completed','m',str(n),'0','0','0',str(n))
          for job,n in [('',20000),('private-job',90000),('',37000),('private-job',20000)]]
    facts={'private-turn':dict(turn_id='private-turn',internal=False,state='COMPLETED',error_code='')}
    case,=analyze(rows,facts)
    assert case['growth_request']==3 and case['largest_growth']==17000
    assert case['child_initial_input']==90000 and case['large_input_drops']==1
    assert case['child_tokens']==110000
    assert 'private-' not in json.dumps(case)


def test_unknown_history_is_not_counted_as_success_or_empty_delivery():
    case,=analyze([('t','',10,None,None,None,None,None,None,None)],
                 {'t':dict(turn_id='t',internal=None,state=None,error_code='')})
    assert case['state'] is None and case['artifacts'] is None
    assert case['incomplete']==1 and case['cache_ratio'] is None
