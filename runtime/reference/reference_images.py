"""Extract bounded public picture choices without requesting any of them."""
import hashlib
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


class PageImages(HTMLParser):
    def __init__(self,page,validate):
        super().__init__()
        self.page=page
        self.validate=validate
        self.choices={}
        self.picture=None
        self.enclosing=set()

    def handle_endtag(self,tag):
        self.enclosing.discard(tag)
        if tag=='picture':
            self.picture=None
        self.enclosing=set()

    def handle_starttag(self,tag,attrs):
        if tag in ('article','p','figure','a','nav','header','footer','aside'):
            self.enclosing.add(tag)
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
        if tag=='img':
            if self.enclosing.intersection({'a','nav','header','footer','aside'}):
                choice['context']='linked'
            elif self.enclosing.intersection({'article','p','figure'}):
                choice['context']='body'
        if name:
            choice['alt']=name
        if width:
            choice['width_hint']=width
        if key in self.choices:
            old=self.choices[key][1]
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
                    value['source'] in ('original','link','cover'),value.get('context')=='body',
                    bool(value.get('alt')),width)
        return sorted((item for _,item in self.choices.values()),key=weight,reverse=True)[:24]
