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


def test_discovery_receipts_recognize_official_public_note_paths_only():
    from run_real_reference_discovery import match
    note='ac'*12
    for url in ['https://www.rednote.com/en/discovery/item/'+note,
                'https://www.xiaohongshu.com/explore/'+note,
                'https://xhslink.cn/o/Abcd1234','https://xhslink.com/a/abcdefg']:
        assert match('xiaohongshu',url,'page')
        assert not match('xiaohongshu',url,'image_link')
        assert not match('xiaohongshu',url+'?private=1','page')
    for url in ['https://xhslink.cn.evil.org/o/abc1234',
                'https://untrusted@www.xiaohongshu.com/explore/'+note,
                'https://xhslink.com/user/abcdefg',
                'https://www.rednote.com:444/en/explore/'+note]:
        assert not match('xiaohongshu',url,'page')
