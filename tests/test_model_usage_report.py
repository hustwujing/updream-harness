from pathlib import Path
from importlib.util import module_from_spec, spec_from_file_location
import pytest

spec=spec_from_file_location("usage_report",Path(__file__).resolve().parents[1]/"tools/model_usage_report.py")
report=module_from_spec(spec)
spec.loader.exec_module(report)


def test_usage_reconciles_components_and_never_prices_missing_receipts():
    rates={'m':dict(ordinary_input=1,cache_read=0.1,cache_write=2,output=4)}
    rows=[('a',False,100,'completed','m','10','60','10','20','80'),
          ('a',True,30,'failed','m',None,None,None,None,None),
          ('b',False,8,None,None,None,None,None,None,None)]
    result=report.summarize(rows,rates)
    assert result['turns']==2 and result['tokens']==138 and result['p95_turn_tokens']==130
    child,main,missing=result['groups']
    assert child['failed_tokens']==30 and child['estimated_cost'] is None
    assert main['estimated_cost']=='0.000116'
    assert missing['model']=='unattributed' and missing['incomplete']==1
    assert report.summarize(rows)['groups'][1]['estimated_cost'] is None
    with pytest.raises(ValueError):
        report.summarize(rows,{'m':dict(rates['m'],output=-1)})


def test_failed_cost_is_a_subset_and_missing_prices_never_become_zero():
    rates={'m':dict(ordinary_input=1,cache_read=0.1,cache_write=2,output=4)}
    rows=[('a',False,100,'failed','m','10','60','10','20','80')]
    summary=report.summarize(rows,rates)
    assert summary['groups'][0]['failed_cost']==summary['estimated_cost']=='0.000116'
    assert summary['groups'][0]['cost_by_type']['output']=='0.00008'
    assert report.summarize(rows)['estimated_cost'] is None


def test_reconcile_matches_both_ids_and_rejects_disagreement(tmp_path):
    import json
    def event(turn,model):
        fields=dict(model_request_id='r',turn_id=turn,model=model,input_tokens=80,
            ordinary_input_tokens=10,cache_read_input_tokens=60,cache_write_input_tokens=10,
            output_tokens=20,outcome='success')
        return json.dumps(dict(signal='log',event_name='model.request.finished',
            attributes={'updream.'+k:v for k,v in fields.items()}))+'\n'
    path=tmp_path/'sample'
    path.write_text(event('other','no')+event('a','m')*2)
    source=[('a',False,100,None,None,None,None,None,None,None,'model:r')]
    recovered,count=report.recover_from_logs(source,[path])
    assert count==1 and recovered[0][4]=='m'
    path.write_text(event('a','m')+event('a','n'))
    recovered,count=report.recover_from_logs(source,[path])
    assert not count and recovered[0][4] is None
