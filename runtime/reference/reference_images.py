"""Extract bounded public picture choices without requesting any of them."""
import hashlib
import json
from html.parser import HTMLParser
import re
from urllib.parse import urljoin,urlsplit

from .reference_posts import text


def dimension(value):
    if isinstance(value,str) and re.fullmatch('[0-9]{1,5}',value):
        return int(value)
    return 0


def responsive(value):
    options=[]
    for item in value.split(',')[:32]:
        pair=item.split()
        if len(pair)==2 and re.fullmatch('[0-9]{1,5}w',pair[1]):
            options.append((int(pair[1][:-1]),pair[0]))
    return max(options,default=(0,''))


def article_covers(page,script):
    """Only consume an explicit video poster from this article's own literal data."""
    parsed=urlsplit(page)
    article=re.fullmatch(r'/rain/a/([A-Za-z0-9]{16})/?',parsed.path)
    if parsed.netloc!='news.qq.com' or not article:
        return
    start=re.match(r'\s*window\.DATA\s*=\s*',script)
    if not start:
        return
    try:
        doc,end=json.JSONDecoder().raw_decode(script,start.end())
    except (ValueError,RecursionError):
        return
    if (script[end:].strip() not in ('',';') or not isinstance(doc,dict)
            or doc.get('article_id')!=article[1]):
        return
    media=doc.get('originAttribute')
    if not isinstance(media,dict):
        return
    for key,row in media.items():
        if not re.fullmatch(r'VIDEO_[0-9]{1,3}',key) or not isinstance(row,dict):
            continue
        raw=row.get('img')
        if not isinstance(raw,str) or len(raw)>2048 or not re.fullmatch(
                r'https?://puui\.qpic\.cn/[A-Za-z0-9_./-]+',raw):
            continue
        if set(raw.split('/')) & {'.','..'}:
            continue
        yield 'https://'+raw.split('://',1)[1],dimension(str(row.get('width','')))


def hidden(row):
    return 'hidden' in row or bool(re.search(
        r'(?:^|;)\s*display\s*:\s*none\s*(?:!\s*important\s*)?(?:;|$)',row.get('style') or '',re.I))


class PageImages(HTMLParser):
    def __init__(self,page,validate):
        super().__init__()
        self.page=page
        self.validate=validate
        self.choices={}
        self.picture=None
        self.enclosing={}
        self.pending=None
        self.in_script=False

    def handle_endtag(self,tag):
        if tag in self.enclosing:
            self.enclosing[tag]-=1
            if not self.enclosing[tag]:
                del self.enclosing[tag]
        if tag=='picture':
            self.picture=None
        if tag=='script':
            self.in_script=False
        if tag in ('article','figure','section','aside','footer'):
            self.pending=None

    def handle_data(self,data):
        if self.in_script:
            for href,width in article_covers(self.page,data):
                self.add(href,'video_cover',width,'')
            return
        if self.pending and data.strip():
            value=text(data)
            if value and '@' not in value and 'www.' not in value and 'nearby_text' not in self.pending:
                self.pending['nearby_text']=value
            self.pending=None

    def handle_starttag(self,tag,attrs):
        if tag=='script':
            self.in_script=True
        if tag in ('article','p','figure','a','nav','header','footer','aside'):
            self.enclosing[tag]=self.enclosing.get(tag,0)+1
        if self.pending:
            self.gap+=1
            if tag not in ('p','span','figcaption','em','strong','br','b','i') or self.gap>3:
                self.pending=None
        if tag=='img' and hidden(dict(attrs)):
            return
        if tag=='picture':
            self.picture=(0,'')
            return
        if tag not in ('img','source','meta','a','link') or len(self.choices)>=128:
            return
        row={k:v for k,v in attrs if v}
        width=dimension(row.get('width'))
        height=dimension(row.get('height'))
        name=text(row.get('alt') or row.get('title'))
        if tag=='source' and self.picture is not None:
            self.picture=max(self.picture,responsive(row.get('srcset','')))
            return
        if tag=='img':
            if (width and width<64) or (height and height<64):
                return
            best=max(self.picture or (0,''),responsive(row.get('data-srcset') or row.get('srcset','')))
            original=row.get('data-original') or row.get('data-origin') or row.get('data-full')
            href=original or best[1] or row.get('data-src') or row.get('src')
            if not original and best[0]:
                width=best[0]
            source='original' if original else 'responsive' if best[1] else 'image'
        elif tag=='meta' and (row.get('property') or row.get('name')) in (
                'og:image','og:image:url','og:image:secure_url','twitter:image','twitter:image:src'):
            href=row.get('content')
            source='cover'
        elif tag=='link' and row.get('rel')=='image_src':
            href=row.get('href')
            source='cover'
        elif tag=='a':
            href=row.get('href','')
            if not re.search(r'\.(jpe?g|png|webp)(?:[?#]|$)',href,re.I):
                return
            source='link'
        else:
            return
        self.add(href,source,width,name)

    def add(self,href,source,width,name):
        if len(self.choices)>=128:
            return
        if not href or len(href)>4096 or href.startswith(('#','?')) or re.search(r'[\x00-\x20\\]',href):
            return
        try:
            location=self.validate(urljoin(self.page,href))
            host=urlsplit(location).hostname
        except (ValueError,UnicodeError):
            return
        if location==self.page or re.search(r'\.(?:svg|ico|js|css|mp4|mp3)$',urlsplit(location).path,re.I):
            return
        key=hashlib.sha256((self.page+'\0'+location).encode()).hexdigest()
        choice=dict(id=key,host=host,source=source)
        if source in ('image','responsive','original'):
            if self.enclosing.keys() & {'a','nav','header','footer','aside'}:
                choice['context']='linked'
            elif self.enclosing.keys() & {'article','p','figure'}:
                choice['context']='body'
                self.pending=choice
                self.gap=0
        if name:
            choice['alt']=name
        if width:
            choice['width_hint']=width
        if key in self.choices:
            old=self.choices[key][1]
            if self.pending is choice:
                old['context']='body'
                self.pending=old
            if source=='video_cover':
                old['source']=source
            if name and 'alt' not in old:
                old['alt']=name
            if width:
                old['width_hint']=max(width,old.get('width_hint',0))
        else:
            self.choices[key]=(location,choice)

    def candidates(self):
        def weight(value):
            width=value.get('width_hint',0)
            return (value.get('context')!='linked',not width or width>=320,
                    value['source']=='video_cover',
                    value['source'] in ('original','link','cover'),value.get('context')=='body',
                    bool(value.get('alt')),width)
        return sorted((item for _,item in self.choices.values()),key=weight,reverse=True)[:24]
