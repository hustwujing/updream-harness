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
