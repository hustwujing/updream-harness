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
