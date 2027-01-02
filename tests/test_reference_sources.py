import json
import httpx
import pytest
from pydantic import ValidationError
from sandbox_harness.services.reference_service.sources import Lookup, SearchSources, SourceFailure


async def test_web_results_require_sources_and_keep_no_raw_text():
    calls=[]
    async def reply(req):
        calls.append(req)
        assert req.url.host=='llmapi.bilibili.co'
        assert json.loads(req.content)['tools']==[{'type':'deepseek_web_search'}]
        return httpx.Response(200,json={'status':'completed','output':[
            {'type':'message','content':[{'type':'output_text','text':'private raw text',
             'annotations':[{'type':'url_citation','title':'Example','url':'https://example.com/path?key=secret'},
                            {'type':'url_citation','url':'https://example.com/path'},
                            {'type':'url_citation','url':'https://127.0.0.1/x'},
                            {'type':'url_citation','url':'file:///test'}]}]}]})
    adapter=SearchSources(web_key='fixture',transport=httpx.MockTransport(reply))
    result=await adapter.lookup(Lookup(source='web',query='example'))
    assert result==[{'title':'Example','url':'https://example.com/path'}]
    assert len(calls)==1
    with pytest.raises(ValidationError):
        Lookup(source='web',query='example',url='http://example.net')


async def test_video_candidates_bounded_and_deduplicated():
    async def reply(req):
        assert req.url.path=='/main/search' and req.url.params['keyword']=='山间'
        assert req.url.params['sign']
        item={'title':'<em>山间</em>航拍','type':'video','aid':123456}
        return httpx.Response(200,json={'code':0,'result':[item,item]})
    adapter=SearchSources(bili_key='public-fixture',bili_secret='fake-key',bili_source='test',
                          transport=httpx.MockTransport(reply))
    assert await adapter.lookup(Lookup(source='bilibili',query='山间'))==[
        {'title':'山间航拍','url':'https://www.bilibili.com/video/av123456'}]


async def test_unconfigured_and_upstream_errors():
    calls=[]
    async def fail(req):
        calls.append(1)
        return httpx.Response(429,text='sensitive error')
    source=SearchSources(transport=httpx.MockTransport(fail))
    query=Lookup(source='web',query='test')
    with pytest.raises(SourceFailure,match='unconfigured'):
        await source.lookup(query)
    assert not calls
    source=SearchSources(web_key='fixture',transport=httpx.MockTransport(fail))
    with pytest.raises(SourceFailure,match='limited'):
        await source.lookup(query)
    assert calls==[1]


@pytest.mark.parametrize('reply',[
    {'status':'failed','output':[]},
    {'status':'completed','output':[None]},
    {'status':'completed','output':None},
])
async def test_reject_failed_web_response(reply):
    async def handle(req):
        return httpx.Response(200,json=reply)
    adapter=SearchSources(web_key='fixture',transport=httpx.MockTransport(handle))
    with pytest.raises(SourceFailure):
        await adapter.lookup(Lookup(source='web',query='test'))


async def test_size_limited_response():
    async def handle(req):
        return httpx.Response(200,content=b'x'*(2*1024*1024+1))
    adapter=SearchSources(web_key='fixture',transport=httpx.MockTransport(handle))
    with pytest.raises(SourceFailure,match='too_large'):
        await adapter.lookup(Lookup(source='web',query='test'))


@pytest.mark.parametrize('failure',[301,400,401,403,409,429,500,502,503,504,
                                    httpx.ConnectTimeout,httpx.ReadTimeout,httpx.ConnectError])
async def test_slot_released_on_first_failure(failure):
    import asyncio
    seen=[]
    async def handler(request):
        seen.append(1)
        if len(seen)==1:
            if isinstance(failure,int):
                return httpx.Response(failure)
            raise failure('test')
        return httpx.Response(200,json={'status':'completed','output':[]})
    client=SearchSources(web_key='test',transport=httpx.MockTransport(handler),concurrency=1)
    q=Lookup(source='web',query='test')
    with pytest.raises(SourceFailure):
        await client.lookup(q)
    assert await asyncio.wait_for(client.lookup(q),.5)==[]
    assert len(seen)==2


async def test_http_rejection_releases_before_slow_close():
    import asyncio
    pending=asyncio.Event()
    closing=asyncio.Event()
    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError('must not read failure body')
            yield b''
        async def aclose(self):
            closing.set()
            await pending.wait()
    async def handler(request):
        if not closing.is_set():
            return httpx.Response(500,stream=Slow())
        return httpx.Response(200,json={'status':'completed','output':[]})
    client=SearchSources(web_key='test',transport=httpx.MockTransport(handler),concurrency=1)
    q=Lookup(source='web',query='test')
    task=asyncio.create_task(client.lookup(q))
    try:
        await asyncio.wait_for(closing.wait(),1)
        assert await asyncio.wait_for(client.lookup(q),.5)==[]
    finally:
        pending.set()
        with pytest.raises(SourceFailure):
            await task


async def test_cancel_returns_slot_without_oversubscription():
    import asyncio
    from fastapi import HTTPException
    entered=asyncio.Event()
    async def handler(request):
        if request.method=='GET':
            return httpx.Response(200,json={'result':[]})
        if not entered.is_set():
            entered.set()
            await asyncio.Event().wait()
        return httpx.Response(200,json={'status':'completed','output':[]})
    client=SearchSources(web_key='test',bili_key='fixture',bili_secret='fixture',bili_source='test',
                         transport=httpx.MockTransport(handler),concurrency=1)
    q=Lookup(source='web',query='test')
    task=asyncio.create_task(client.lookup(q))
    await asyncio.wait_for(entered.wait(),1)
    try:
        with pytest.raises(HTTPException) as exc:
            await client.lookup(q)
        assert exc.value.status_code==429
        assert await client.lookup(Lookup(source='bilibili',query='test'))==[]
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert await asyncio.wait_for(client.lookup(q),.5)==[]


@pytest.mark.parametrize('status',[204,408,500])
async def test_unsuccessful_response_never_waits_for_error_body_or_close(status):
    import asyncio
    class Blocked(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.Event().wait()
            yield b''
        async def aclose(self):
            await asyncio.Event().wait()
    async def handle(req):
        return httpx.Response(status,stream=Blocked())
    adapter=SearchSources(web_key='fixture',transport=httpx.MockTransport(handle),concurrency=1)
    with pytest.raises(SourceFailure,match='reference_source_unavailable'):
        await asyncio.wait_for(adapter.lookup(Lookup(source='web',query='one')),timeout=.5)


@pytest.mark.parametrize('source,expected',[
    ('moegirl','https://zh.moegirl.org.cn/topic'),
    ('bwiki','https://wiki.biligame.com/entry'),
    ('images','https://example.com/frame.png')])
async def test_source_scoped_search(source,expected):
    async def handle(req):
        assert req.url.host=='llmapi.bilibili.co'
        return httpx.Response(200,json={'status':'completed','output':[{
            'type':'web_search_call','action':{'sources':[{'url':url} for url in [
                'https://zh.moegirl.org.cn.example.net/topic','https://example.com/note',
                'https://example.com/frame.png','https://zh.moegirl.org.cn/topic','https://wiki.biligame.com/entry']]}}]})
    adapter=SearchSources(web_key='test',transport=httpx.MockTransport(handle))
    results=await adapter.lookup(Lookup(source=source,query='topic'))
    if source=='images':
        assert results[0]['kind']=='image_link' and results[0]['url']==expected
        assert all(row['kind']=='page' for row in results[1:])
    else:
        assert [r['url'] for r in results]==[expected]


async def test_article_scope_ignores_video_hits():
    async def handle(req):
        assert req.url.params['search_type']=='article'
        return httpx.Response(200,json={'result':[{'type':'article','id':123,'title':'picture'},
                                                {'type':'video','aid':123}]})
    adapter=SearchSources(bili_key='fixture',bili_secret='fixture',bili_source='test',
                          transport=httpx.MockTransport(handle))
    assert await adapter.lookup(Lookup(source='bilibili_opus',query='test'))==[
        {'title':'picture','url':'https://www.bilibili.com/read/cv123'}]


@pytest.mark.parametrize('source,site,accepted',[
    ('bilibili_web','www.bilibili.com',['/video/BV1ab411a7Mi','/video/av567']),
    ('bilibili_opus_web','www.bilibili.com',['/read/cv569','/opus/112233']),
    ('douyin','www.douyin.com',['/video/7253434543767998321'])])
async def test_video_web_search_verifies_structured_citations(source,site,accepted):
    requests=[]
    async def reply(req):
        if req.method=='GET':
            assert source=='douyin' and req.url.path=='/share/video/7253434543767998321/'
            return douyin_page('7253434543767998321','纸船')
        requests.append(req)
        assert req.method=='POST' and req.url.host=='llmapi.bilibili.co'
        data=json.loads(req.content)
        assert 'site:'+site in data['input'] and '纸船' in data['input']
        hits=['https://'+site+p for p in [
            '/video/av0','/video/BV123','/user/42','/note/1234','/search/abc',
            '/video/1234/other','/opus/1234/extra','/read/cv1/offer','/read/cv0',
            *[p+'/?tracking=secret' for p in accepted],*accepted]]
        hits.extend(['https://'+site+'.test'+accepted[0],'https://else.test'+accepted[0],
                     'https://'+site+'@else.test'+accepted[0]])
        return httpx.Response(200,json={'status':'completed','output':[
            {'type':'message','content':[{'type':'output_text','text':'https://'+site+accepted[0]}]},
            {'type':'web_search_call','action':{'sources':[{'url':u,'title':'<em>纸船</em>'} for u in hits]}}]})
    adapter=SearchSources(web_key='test',transport=httpx.MockTransport(reply))
    result=await adapter.lookup(Lookup(source=source,query='纸船',limit=10))
    assert result==[{'title':'纸船','url':'https://'+site+p} for p in accepted]
    assert len(requests)==1


async def test_image_page_hint_does_not_displace_direct_link():
    async def reply(req):
        return httpx.Response(200,json={'status':'completed','output':[{'type':'message','content':[{
            'annotations':[{'type':'url_citation','url':url,'title':'参考'} for url in [
                'https://example.org/note?private=1','https://example.org/planet.JPG?tracking=1',
                'https://example.org/planet.JPG','https://127.0.0.1/hidden.jpg']]}]}]})
    adapter=SearchSources(web_key='test',transport=httpx.MockTransport(reply))
    results=await adapter.lookup(Lookup(source='images',query='planet',limit=2))
    assert results==[dict(title='参考',url='https://example.org/planet.JPG',kind='image_link'),
                    dict(title='参考',url='https://example.org/note',kind='page')]
    assert (await adapter.lookup(Lookup(source='images',query='planet',limit=1)))==results[:1]


async def test_web_search_never_silently_substitutes_internal_route():
    async def forbidden(req):
        raise AssertionError('unexpected_external_call')
    for source in ('bilibili_web','bilibili_opus_web','douyin','xiaohongshu'):
        adapter=SearchSources(bili_key='fixture',bili_secret='fixture',bili_source='test',
                              transport=httpx.MockTransport(forbidden))
        with pytest.raises(SourceFailure,match='unconfigured'):
            await adapter.lookup(Lookup(source=source,query='test'))


def test_live_discovery_deadlines_fit_the_frozen_job_and_do_not_expand_station_wait():
    from sandbox_harness.common.catalog.reference_import import import_catalog
    from sandbox_harness.common.catalog.reference_client import (
        DISCOVERY_RPC_TIMEOUT,DISCOVERY_SERVICE_TIMEOUT,WEB_SEARCH_TIMEOUT,STATION_SEARCH_TIMEOUT)
    op=next(v for v in import_catalog().payload.operations if v.id=='reference.discover')
    assert STATION_SEARCH_TIMEOUT==6
    assert 45<WEB_SEARCH_TIMEOUT<DISCOVERY_SERVICE_TIMEOUT<DISCOVERY_RPC_TIMEOUT<op.timeout_seconds<=150
    assert min(DISCOVERY_SERVICE_TIMEOUT-WEB_SEARCH_TIMEOUT,
               DISCOVERY_RPC_TIMEOUT-DISCOVERY_SERVICE_TIMEOUT,
               op.timeout_seconds-DISCOVERY_RPC_TIMEOUT)>=10
    assert op.retry_policy['max_pre_accept_attempts']==1 and not op.retry_policy['deterministic']


def test_image_request_is_bounded_and_separates_evidence_from_a_web_page():
    source=SearchSources(web_key='test')
    body=json.loads(source.request(Lookup(source='images',query='山景云海',limit=3)).content)
    assert '山景云海' in body['input'] and '3' in body['input']
    assert '原图' in body['input'] and '来源页' in body['input']
    text=json.loads(source.request(Lookup(source='douyin',query='山景',limit=2)).content)['input']
    assert 'site:www.douyin.com/video/' in text and '山景' in text


async def test_final_citations_are_not_displaced_by_search_candidates():
    async def reply(req):
        return httpx.Response(200,json={'status':'completed','output':[
            {'type':'web_search_call','action':{'sources':[
                {'title':'1','url':'https://example.com/unselected'},
                {'title':'al','url':'https://example.com/study?old=1'}]}},
            {'type':'message','content':[{'type':'output_text','text':'not a source',
                'annotations':[{'type':'url_citation','title':'Pacific photograph',
                    'url':'https://example.com/study#selected'}]}]}]})
    adapter=SearchSources(web_key='test',transport=httpx.MockTransport(reply))
    assert await adapter.lookup(Lookup(source='images',query='Pacific',limit=1))==[
        {'url':'https://example.com/study','title':'Pacific photograph','kind':'page'}]
    assert await adapter.lookup(Lookup(source='web',query='Pacific',limit=1))==[
        {'url':'https://example.com/study','title':'Pacific photograph'}]


@pytest.mark.parametrize('phase,response',[
    ('incomplete',httpx.Response(200,json={'status':'incomplete','output':[]})),
    ('upstream_failed',httpx.Response(200,json={'status':'failed','error':'do-not-log'})),
    ('invalid_payload',httpx.Response(200,content=b'not json')),
    ('http_5xx',httpx.Response(502,text='do-not-log')),
])
async def test_reference_diagnoses_provider_failure_without_private_data(phase,response,caplog):
    async def reply(request):
        return response
    source=SearchSources(web_key='test',transport=httpx.MockTransport(reply))
    with pytest.raises(SourceFailure):
        await source.lookup(Lookup(source='douyin',query='do-not-log'))
    assert 'reference.search.'+phase in caplog.messages
    assert 'do-not-log' not in caplog.text


async def test_completed_web_search_tolerates_unset_optional_annotation_arrays():
    async def reply(request):
        if request.method=='GET':
            return douyin_page('78267474647703','clip')
        return httpx.Response(200,json={'status':'completed','output':[
            {'type':'message','content':[{'type':'output_text','annotations':None}]},
            {'type':'web_search_call','action':{'sources':None}},
            {'type':'web_search_call','action':{'sources':[{'title':'clip','url':'https://www.douyin.com/video/78267474647703'}]}}]})
    source=SearchSources(web_key='test',transport=httpx.MockTransport(reply))
    hits=await source.lookup(Lookup(source='douyin',query='clip'))
    assert hits==[dict(title='clip',url='https://www.douyin.com/video/78267474647703')]


async def test_xiaohongshu_keeps_only_linked_notes_without_assuming_video():
    note='68afab12000000001aa19ced'
    other='67a099fe00000000abcde002'
    site='https://www.xiaohongshu.com'
    calls=[]
    async def response(req):
        calls.append(req.url.host)
        assert req.url.host=='llmapi.bilibili.co'
        assert 'site:www.xiaohongshu.com' in json.loads(req.content)['input']
        links=[site+'/explore/'+note+'/?xsec_token=private',site+'/discovery/item/'+note,
               site+'/discovery/item/'+other+'#bad',site+'/user/profile/'+note,
               site+'/search_result?keyword=note',site+'/explore/'+other+'/extra',
               site+'/explore/'+other[:-1],site+'/explore/'+'z'*24,site+'/video/'+note,
               'https://www.xiaohongshu.com.test/explore/'+other,'https://xhslink.com/abc']
        return httpx.Response(200,json={'status':'completed','output':[
           {'type':'message','content':[{'text':site+'/explore/'+'a'*24,
            'annotations':[{'type':'url_citation','url':u,'title':'参考'} for u in links]}]}]})
    adapter=SearchSources(web_key='fixture',transport=httpx.MockTransport(response))
    results=await adapter.lookup(Lookup(query='折纸',source='xiaohongshu',limit=20))
    assert results==[dict(url=site+'/explore/'+note,title='参考',kind='page'),
                     dict(url=site+'/discovery/item/'+other,title='参考',kind='page')]
    assert len(calls)==1


@pytest.mark.parametrize('source,site',[('douyin','www.douyin.com/video/'),('xiaohongshu','www.xiaohongshu.com')])
def test_social_discovery_asks_for_cited_post_titles(source,site):
    body=json.loads(SearchSources(web_key='fixture').request(Lookup(source=source,query='云海',limit=3)).content)
    assert 'site:'+site in body['input'] and '云海' in body['input']
    assert '原始标题' in body['input'] and '不补齐' in body['input']


def douyin_page(number,title,*,author='作者',video=True):
    entry={'aweme_id':number,'desc':title,'author':{'nickname':author},
           'video':{'play_addr':{'url_list':['https://example.invalid/test']}} if video else {}}
    data={'loaderData':{'video':{'videoInfoRes':{'item_list':[entry]}}}}
    return httpx.Response(200,headers={'content-type':'text/html'},
        text='<script>window._ROUTER_DATA = '+json.dumps(data)+';</script>')


def douyin_search(items):
    return httpx.Response(200,json={'status':'completed','output':[
        {'type':'web_search_call','action':{'sources':[
            {'title':title,'url':'https://www.douyin.com/video/'+number+'?origin=private'}
            for number,title in items]}}]})


async def test_rank_douyin_after_identity_verification_and_before_limit():
    checked=[]
    titles=['人物和猫','非遗手工课','烟火大会','打铁花 #非遗','镜头中的打铁花 #非遗 #烟火','不相关']
    async def reply(req):
        if req.method=='POST':
            checked.append('search')
            return douyin_search([(str(n),'打铁花') for n in range(1,7)]+[('5','duplicate')])
        assert req.url.host=='www.iesdouyin.com' and not req.url.query
        assert not {'authorization','cookie','referer'}.intersection(req.headers.keys())
        assert 'private' not in str(req.url) and '非遗' not in str(req.url)
        n=req.url.path.rstrip('/').split('/')[-1]
        checked.append(n)
        return douyin_page(n,titles[int(n)-1])
    source=SearchSources(web_key='test',transport=httpx.MockTransport(reply),concurrency=1)
    result=await source.lookup(Lookup(source='douyin',query='打铁花 非遗 烟火',limit=2))
    assert [r['title'] for r in result]==[titles[4],titles[3]]
    assert [r['url'] for r in result]==['https://www.douyin.com/video/5','https://www.douyin.com/video/4']
    assert checked==['search','1','2','3','4','5','6']


async def test_douyin_identity_mismatch_failed_page_and_non_video_do_not_backfill():
    async def reply(req):
        if req.method=='POST':
            return douyin_search([(str(i),'原片') for i in range(1,6)])
        key=req.url.path.rstrip('/').split('/')[-1]
        if key=='1':return douyin_page('999','原片')
        if key=='2':return douyin_page(key,'原片',video=False)
        if key=='3':raise httpx.ReadTimeout('sensitive')
        if key=='4':return httpx.Response(200,text='<html>原片</html>')
        return douyin_page(key,'人物和猫')
    source=SearchSources(web_key='test',transport=httpx.MockTransport(reply))
    assert await source.lookup(Lookup(source='douyin',query='原片'))==[]


@pytest.mark.parametrize('query,match,rejected',[
    ('ＡＩ 插画','AI 教程 #插画','mountain'),
    ('西湖日落延时','西湖日落的延时摄影','西湖公园夜景'),
    ('一只猫','一只猫在睡觉','我的猫'),
    ('Iron Fire','Iron Fire show','ironic fire')])
async def test_douyin_title_normalization(query,match,rejected):
    async def reply(req):
        if req.method=='POST':return douyin_search([('1','domain'),('2','domain')])
        key=req.url.path.rstrip('/').split('/')[-1]
        return douyin_page(key,match if key=='2' else rejected)
    source=SearchSources(web_key='test',transport=httpx.MockTransport(reply))
    assert await source.lookup(Lookup(source='douyin',query=query))==[
        {'title':match,'url':'https://www.douyin.com/video/2'}]


async def test_douyin_rejected_check_stops_and_releases_capacity():
    calls=[]
    class Refusal(httpx.AsyncByteStream):
        async def __aiter__(self):
            pytest.fail('unexpected body read')
            yield b''
        async def aclose(self):
            async with source.capacity.acquire('web'):
                pass
    async def reply(req):
        if req.method=='POST':return douyin_search([('1','title'),('2','title')])
        calls.append(1)
        return httpx.Response(429,stream=Refusal())
    source=SearchSources(web_key='test',transport=httpx.MockTransport(reply),concurrency=1)
    with pytest.raises(SourceFailure) as exc:
        await source.lookup(Lookup(source='douyin',query='title'))
    assert exc.value.phase=='incomplete' and len(calls)==1


async def test_douyin_withdrawal_blocks_the_next_metadata_request():
    calls=[]
    async def reply(req):
        if req.method=='POST':return douyin_search([('1','a'),('2','b')])
        calls.append(1)
        return douyin_page('1','topic')
    source=SearchSources(web_key='test',transport=httpx.MockTransport(reply),concurrency=1)
    with pytest.raises(SourceFailure):
        await source.lookup(Lookup(source='douyin',query='topic'),allowed=lambda:not calls)
    assert len(calls)==1


async def test_douyin_uses_one_public_work_per_id_and_no_raw_links():
    calls=[]
    async def reply(req):
        calls.append(req.method)
        if req.method=='POST':
            urls=['https://www.iesdouyin.com/share/video/1/?key=private',
                  'https://www.douyin.com/video/1','https://m.douyin.com/video/2',
                  'https://www.douyin.com/video/3']
            return httpx.Response(200,json={'status':'completed','output':[{'type':'web_search_call',
                'action':{'sources':[{'url':url} for url in urls]}}]})
        key=req.url.path.split('/')[-2]
        return douyin_page(key,{'1':'传统工艺展示','2':'打开 https://example.com/private','3':'无关'}[key],
                           author='手工匠人')
    adapter=SearchSources(web_key='fixture',transport=httpx.MockTransport(reply))
    hits=await adapter.lookup(Lookup(source='douyin',query='手工匠人 工艺'))
    assert hits==[dict(title='手工匠人 · 传统工艺展示',url='https://www.douyin.com/video/1')]
    assert calls==['POST','GET','GET','GET']


async def test_douyin_collection_extracts_only_individually_titled_work_links():
    calls=[]
    async def reply(req):
        calls.append(req.url.host)
        if req.method=='POST':
            return httpx.Response(200,json={'status':'completed','output':[{'type':'web_search_call',
                'action':{'sources':[{'url':'https://www.douyin.com/shipin/500?private=1'},
                {'url':'https://www.douyin.com/shipin/500/'},
                {'url':'https://www.douyin.com/videos/401'}]}}]})
        assert req.url.host=='www.douyin.com' and req.url.path=='/shipin/500'
        assert not req.url.query and 'authorization' not in req.headers
        return httpx.Response(200,headers={'content-type':'text/html; charset=utf-8'},text="""
        <title>打铁花</title><a href="/video/89">00:26</a>
        <a href="https://www.douyin.com/video/89?extra=tracking"><b>打铁花</b> 非遗演出</a>
        <a href="/video/90">宠物</a>打铁花
        <a href="https://evil.example/video/91">打铁花</a>
        <a href="https://www.douyin.com/video/92">打铁花 非遗</a>
        <a href="/video/93">打铁花 非遗</a>
        <a href="/user/94">打铁花</a>
        <a href="/video/95">00:30</a><span>打铁花</span>
        <a href="//example.net/video/96">打铁花</a>
        <script>let url="https://www.douyin.com/video/97";</script>""")
    hits=await SearchSources(web_key='test',transport=httpx.MockTransport(reply)).lookup(
        Lookup(query='打铁花 非遗',source='douyin',limit=3))
    assert [x['url'] for x in hits]==['https://www.douyin.com/video/89','https://www.douyin.com/video/92']
    assert [x['title'] for x in hits]==['打铁花 非遗演出','打铁花 非遗']
    assert calls==['llmapi.bilibili.co','www.douyin.com']


async def test_douyin_collection_bounds_and_failed_sibling():
    seen=[]
    async def reply(req):
        if req.method=='POST':
            return httpx.Response(200,json={'status':'completed','output':[{'type':'web_search_call',
                'action':{'sources':[{'url':f'https://www.douyin.com/shipin/{i}'} for i in range(1,12)]}}]})
        seen.append(req.url.path)
        if req.url.path=='/shipin/1':
            return httpx.Response(302,headers={'location':'https://external.example/private'})
        if req.url.path=='/shipin/2':
            return httpx.Response(200,headers={'content-type':'text/html'},text='x'*(2*1024**2+1))
        return httpx.Response(200,headers={'content-type':'text/html'},text='<a href="/video/600">纸船教程</a>')
    hits=await SearchSources(web_key='test',transport=httpx.MockTransport(reply)).lookup(
        Lookup(query='纸船',source='douyin',limit=3))
    assert hits==[{'title':'纸船教程','url':'https://www.douyin.com/video/600'}]
    assert len(seen)==3


def test_douyin_does_not_pad_compound_queries_with_subject_only_hits():
    from sandbox_harness.services.reference_service.douyin import rank
    rows=[('1',('杭州西湖风光','')),('2',('西湖日落','')),('3',('西湖日出','')),('4',('海边日落',''))]
    assert [x['title'] for x in rank('西湖 日落',rows,3)]==['西湖日落']
    assert not rank('西湖 夜景',rows,3)
    assert len(rank('西湖',rows,3))==3
    assert not rank('西湖 日落',[('1',('西湖风光','旅行者'))],1)


async def test_structured_xhs_shortlinks_and_rednote_without_raw_parameters():
    key='ab'*12
    links=['https://www.rednote.com/en/discovery/item/'+key+'?signature=no',
           'https://www.xiaohongshu.com/explore/'+key,
           'https://xhslink.cn/o/Abcde123456?token=private',
           'https://xhslink.com/o/Abcde123456','https://xhslink.cn/user/name',
           'https://xhslink.cn.evil.org/o/xyz1234567','https://www.rednote.com/en/user/profile/'+key]
    async def reply(req):
        return httpx.Response(200,json={'status':'completed','output':[{'type':'web_search_call',
            'action':{'sources':[{'url':u,'title':'城市漫步'} for u in links]}}]})
    hits=await SearchSources(web_key='test',transport=httpx.MockTransport(reply)).lookup(
        Lookup(source='xiaohongshu',query='城市漫步'))
    assert [v['url'] for v in hits]==[links[0].split('?')[0],links[2].split('?')[0],links[3]]
    assert all(v['kind']=='page' for v in hits)


async def test_distinct_image_sources_before_second_page_from_same_site():
    async def reply(req):
        return httpx.Response(200,json={'status':'completed','output':[{'type':'web_search_call',
            'action':{'sources':[{'url':'https://'+u,'title':'松树'} for u in [
                'a.example.com/one','a.example.com/two','b.example.com/three',
                'c.example.com/picture.jpg','b.example.com/repeat']]}}]})
    hits=await SearchSources(web_key='test',transport=httpx.MockTransport(reply)).lookup(
        Lookup(source='images',query='松树',limit=3))
    assert [v['url'] for v in hits]==['https://c.example.com/picture.jpg','https://a.example.com/one',
                                      'https://b.example.com/three']


async def test_slow_verification_keeps_completed_sibling_and_never_fetches_media(monkeypatch):
    import asyncio
    from sandbox_harness.services.reference_service import douyin
    monkeypatch.setattr(douyin,'CHECK_SECONDS',.1)
    async def reply(req):
        if req.method=='POST':
            return douyin_search([('21','ignored'),('22','ignored')])
        if req.url.path.endswith('/21/'):
            await asyncio.sleep(2)
        return douyin_page('22','水彩画 教程')
    src=SearchSources(web_key='test',transport=httpx.MockTransport(reply),concurrency=2)
    hits=await src.lookup(Lookup(source='douyin',query='水彩画 教程'))
    assert [v['url'] for v in hits]==['https://www.douyin.com/video/22']
    async with src.capacity.acquire('web'),src.capacity.acquire('web'):
        pass


async def test_completed_collection_without_work_links_is_not_a_provider_submission_failure():
    async def reply(req):
        if req.method=='POST':
            return httpx.Response(200,json={'status':'completed','output':[{'type':'web_search_call',
                'action':{'type':'open_page','url':'https://www.douyin.com/shipin/123'}}]})
        return httpx.Response(200,text='<html><title>主题页</title></html>',headers={'content-type':'text/html'})
    hits=await SearchSources(web_key='test',transport=httpx.MockTransport(reply)).lookup(
        Lookup(source='douyin',query='山水'))
    assert hits==[]


async def test_empty_first_three_can_recover_later_cited_collection_without_second_search():
    requests=[]
    async def reply(req):
        requests.append(req.method)
        if req.method=='POST':
            return httpx.Response(200,json={'status':'completed','output':[{'type':'web_search_call',
                'action':{'sources':[{'url':f'https://www.douyin.com/shipin/{i}'} for i in range(1,12)]}}]})
        caption='花灯 教程' if req.url.path=='/shipin/5' else '花灯节'
        return httpx.Response(200,headers={'content-type':'text/html'},text=f'<a href="/video/7">{caption}</a>' if caption=='花灯 教程' else '<a href="/video/6">花灯节</a>')
    hits=await SearchSources(web_key='fixture',transport=httpx.MockTransport(reply)).lookup(
        Lookup(query='花灯 教程',source='douyin',limit=3))
    assert [v['title'] for v in hits]==['花灯 教程']
    assert requests.count('POST')==1 and requests.count('GET')==6
