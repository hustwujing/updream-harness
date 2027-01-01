import pytest
from run_real_reference_video import delivery


def test_media_delivery_is_bound_to_the_confirmed_job_and_visible_item():
    video={'type':'artifact','payload':{'media_job_id':'job','artifact_id':'correct',
            'mime':'video/mp4','partial':False}}
    wrong={'type':'artifact','payload':{**video['payload'],'media_job_id':'other'}}
    assert delivery([wrong,video],'job')=='correct'
    for values in [[wrong],[video,video],[{**video,'payload':{**video['payload'],'partial':True}}]]:
        with pytest.raises(AssertionError):
            delivery(values,'job')
