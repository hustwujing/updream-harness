"""Check public work descriptions before selecting Douyin video citations."""
import asyncio
from html.parser import HTMLParser
import json
import re
import unicodedata
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

MAX_PAGE=1024*1024
MAX_COLLECTIONS=6
FIRST_COLLECTIONS=3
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


def collection_id(url):
    parsed=urlsplit(url)
    if parsed.hostname!='www.douyin.com':
        return None
    found=re.fullmatch(r'/shipin/([1-9][0-9]{0,18})/?',parsed.path)
    return found[1] if found else None


class Collection(HTMLParser):
    """Only aggregate text inside an exact first-party video anchor."""
    def __init__(self):
        super().__init__()
        self.number=None
        self.fragments=[]
        self.items={}

    def handle_starttag(self,tag,attrs):
        if tag=='a':
            self.number=None
            self.fragments=[]
            href=dict(attrs).get('href') or ''
            if not href.startswith(('/video/','https://www.douyin.com/video/')):
                return
            ref=href.partition('?')[0].partition('#')[0]
            self.number=work_id('https://www.douyin.com'+ref if ref.startswith('/') else ref)

    def handle_data(self,data):
        if self.number and len(self.fragments)<64:
            self.fragments.append(data[:256])

    def handle_endtag(self,tag):
        if tag=='a' and self.number:
            title=public_text(''.join(self.fragments),160)
            if (title and not re.fullmatch(r'(?:[0-9]{1,2}:){1,2}[0-9]{2}',title)
                    and len(self.items)<64 and len(title)>len(self.items.get(self.number,''))):
                self.items[self.number]=title
            self.number=None


def collection_rows(page):
    parser=Collection()
    parser.feed(page)
    return {key:(title,'') for key,title in parser.items.items()}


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
        if len(keywords)>1 and not coverage:
            continue
        score=(primary or .95,coverage,match_strength(keywords[0],terms(title.partition('#')[0])))
        if not primary:
            title=(author+' · '+title)[:160]
        ranked.append((score,dict(title=title,url='https://www.douyin.com/video/'+number)))
    ranked.sort(key=lambda item:item[0],reverse=True)
    unique={}
    for _,item in ranked:
        unique.setdefault(tuple(terms(item['title'])),item)
    return list(unique.values())[:limit]


async def inspect(number,transport,capacity,stop,allowed,*,collection=False):
    if stop.is_set() or not allowed():
        return None
    if collection:
        url=f'https://www.douyin.com/shipin/{number}'
        headers={'User-Agent':'Vela/1.0','Accept':'text/html','Accept-Encoding':'identity'}
    else:
        url=f'https://www.iesdouyin.com/share/video/{number}/'
        headers={'User-Agent':'Vela/1.0 (Mobile)','Accept':'text/html,application/xhtml+xml',
                 'Sec-CH-UA-Mobile':'?1','Accept-Encoding':'identity'}
    request=httpx.Request('GET',url,headers=headers,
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
                if len(data)+len(chunk)>(2*MAX_PAGE if collection else MAX_PAGE):
                    return None
                data.extend(chunk)
        page=data.decode('utf-8')
        if collection:
            return collection_rows(page) if '<html' in page.lower() or '<a ' in page.lower() else None
        return description(page,number)
    except (ValueError,TypeError,AttributeError,RecursionError,httpx.HTTPError,TimeoutError,OSError,HTTPException):
        return None
    finally:
        if response is not None:
            try:
                async with asyncio.timeout(.05):
                    await response.aclose()
            except (httpx.HTTPError,TimeoutError,OSError):
                pass


async def verify(lookup,entries,transport,capacity,allowed):
    videos={}
    groups={}
    for url in entries:
        if not url:
            continue
        number=work_id(url)
        if number and len(videos)<pool_size(lookup.limit):
            videos[number]=None
        group=collection_id(url)
        if group and len(groups)<MAX_COLLECTIONS:
            groups[group]=None
    if not videos and not groups:
        return []
    stop=asyncio.Event()
    width=min(3,capacity.limits['web'])
    completed={}

    async def read_batch(numbers,collection):
        for pos in range(0,len(numbers),width):
            if stop.is_set() or not allowed():
                return
            group=numbers[pos:pos+width]
            async def read_one(n):
                value=await inspect(n,transport,capacity,stop,allowed,collection=collection)
                if value is not None:
                    completed[collection,n]=value
            await asyncio.gather(*(read_one(n) for n in group))

    def listed_videos():
        rows={}
        for group in groups:
            for key,row in completed.get((True,group),{}).items():
                rows.setdefault(key,row)
        return rows

    try:
        async with asyncio.timeout(CHECK_SECONDS):
            collections=list(groups)
            await read_batch(collections[:FIRST_COLLECTIONS],True)
            listed=listed_videos()
            if (len(groups)>FIRST_COLLECTIONS and len(completed)==FIRST_COLLECTIONS
                    and not rank(lookup.query,listed.items(),1)):
                await read_batch(collections[FIRST_COLLECTIONS:],True)
                listed=listed_videos()
            await read_batch([n for n in videos if n not in listed],False)
    except TimeoutError:
        pass
    if not completed or not allowed():
        return None
    # One slow page must not discard a completed sibling. Preserve citation order.
    checked=listed_videos()
    for number in videos:
        if (False,number) in completed:
            checked[number]=completed[False,number]
    return rank(lookup.query,checked.items(),lookup.limit)
