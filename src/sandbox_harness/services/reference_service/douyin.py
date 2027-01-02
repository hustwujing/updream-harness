"""Check public work descriptions before selecting Douyin video citations."""
import asyncio
import json
import re
import unicodedata
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

MAX_PAGE=1024*1024
CHECK_SECONDS=7


def pool_size(limit):
    return min(24,max(6,3*limit))


def work_id(url):
    parsed=urlsplit(url)
    if parsed.hostname not in ('www.douyin.com','m.douyin.com','douyin.com','www.iesdouyin.com'):
        return None
    match=re.fullmatch(r'/(?:share/)?video/([1-9][0-9]{0,18})/?',parsed.path)
    return match[1] if match else None


def public_text(value,limit):
    if not isinstance(value,str):
        return ''
    clean=' '.join(value.split())[:limit]
    if not clean.isprintable() or re.search(r'://|[?&]\w+=|[<>]|[a-zA-Z0-9_-]{36,}',clean):
        return ''
    return clean


def description(page,number):
    # Only read the requested work, never recommendations, URLs or scripts.
    match=re.search(r'window\._ROUTER_DATA\s*=\s*',page)
    if not match:
        return None
    document,_=json.JSONDecoder().raw_decode(page,match.end())
    nodes=document.get('loaderData')
    if not isinstance(nodes,dict):
        return None
    for node in nodes.values():
        if not isinstance(node,dict):
            continue
        info=node.get('videoInfoRes') or node.get('awemeDetail')
        if not isinstance(info,dict):
            continue
        for row in info.get('item_list',[info]):
            if not isinstance(row,dict) or str(row.get('aweme_id'))!=number:
                continue
            video=row.get('video')
            if not isinstance(video,dict) or not video.get('play_addr'):
                continue
            title=public_text(row.get('desc'),160)
            user=row.get('author')
            author=public_text(user.get('nickname'),60) if isinstance(user,dict) else ''
            return title,author
    return None


def terms(value):
    return re.findall(r'[a-z0-9]+|[^\W_a-z0-9]+',unicodedata.normalize('NFKC',value).casefold())


def match_strength(phrase,words):
    if phrase.isascii():
        return int(phrase in words)
    if any(phrase in word for word in words):
        return 1
    if len(phrase)<5:
        return 0
    # Allow intervening words in a long unsegmented phrase. An isolated shared
    # prefix (e.g. the name of a city) is insufficient.
    pairs=set(zip(phrase,phrase[1:]))
    present={pair for word in words for pair in zip(word,word[1:])}
    coverage=len(pairs & present)/len(pairs)
    return coverage if coverage>=.75 else 0


def rank(query,results,limit):
    keywords=list(dict.fromkeys(terms(query)))
    if not keywords:
        return []
    ranked=[]
    for number,(title,author) in results:
        if not title:
            continue
        words=terms(title)
        primary=match_strength(keywords[0],words)
        by_author=terms(author)==keywords[:1]
        if not primary and not by_author:
            continue
        coverage=sum(match_strength(k,words) for k in keywords[1:])
        if not primary and len(keywords)>1 and not coverage:
            continue
        score=(primary or .95,coverage,match_strength(keywords[0],terms(title.partition('#')[0])))
        if not primary:
            title=(author+' · '+title)[:160]
        ranked.append((score,dict(title=title,url='https://www.douyin.com/video/'+number)))
    ranked.sort(key=lambda item:item[0],reverse=True)
    return [item for _,item in ranked[:limit]]


async def inspect(number,transport,capacity,stop,allowed):
    if stop.is_set() or not allowed():
        return None
    request=httpx.Request('GET',f'https://www.iesdouyin.com/share/video/{number}/',
        headers={'User-Agent':'Vela/1.0 (Mobile)','Accept':'text/html,application/xhtml+xml',
                 'Sec-CH-UA-Mobile':'?1','Accept-Encoding':'identity'},
        extensions={'timeout':httpx.Timeout(3,connect=2).as_dict()})
    response=None
    try:
        async with capacity.acquire('web'):
            response=await transport.handle_async_request(request)
            if response.status_code in (401,403,429):
                stop.set()
            if (response.status_code!=200 or
                    response.headers.get('content-type','').split(';')[0].lower()!='text/html' or
                    response.headers.get('content-encoding','identity')!='identity'):
                return None
            data=bytearray()
            async for chunk in response.aiter_bytes():
                if len(data)+len(chunk)>MAX_PAGE:
                    return None
                data.extend(chunk)
        return description(data.decode('utf-8'),number)
    except (ValueError,TypeError,AttributeError,RecursionError,httpx.HTTPError,TimeoutError,OSError,HTTPException):
        return None
    finally:
        if response is not None:
            try:
                async with asyncio.timeout(.05):
                    await response.aclose()
            except (httpx.HTTPError,TimeoutError,OSError):
                pass


async def verify(lookup,numbers,transport,capacity,allowed):
    if not numbers:
        return []
    stop=asyncio.Event()
    width=min(3,capacity.limits['web'])
    checked=[]
    try:
        async with asyncio.timeout(CHECK_SECONDS):
            for pos in range(0,len(numbers),width):
                if stop.is_set() or not allowed():
                    break
                group=numbers[pos:pos+width]
                values=await asyncio.gather(*(inspect(n,transport,capacity,stop,allowed) for n in group))
                checked.extend((n,v) for n,v in zip(group,values) if v is not None)
    except TimeoutError:
        pass
    if not checked or not allowed():
        return None
    return rank(lookup.query,checked,lookup.limit)
