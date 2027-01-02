"""Public post metadata. Media locations stay inside one call to reference_links."""
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit


CDN={
    'douyin':('douyinvod.com','douyinpic.com','douyin.com','byteimg.com'),
    'xiaohongshu':('xhscdn.com','xiaohongshu.com'),
}


def approved(platform,url):
    try:
        parsed=urlsplit(url)
        host=parsed.hostname or ''
        if platform=='douyin' and host=='aweme.snssdk.com':
            return (parsed.scheme=='https' and parsed.username is None and parsed.port in (None,443)
                    and parsed.path=='/aweme/v1/playwm/' and bool(parsed.query))
        return (parsed.scheme=='https' and parsed.username is None and parsed.port in (None,443)
                and any(host==suffix or host.endswith('.'+suffix) for suffix in CDN[platform]))
    except (ValueError,TypeError):
        return False


def text(value):
    if not isinstance(value,str):
        return ''
    value=' '.join(value.split())
    if re.search(r'://|[?=<>]|token|cookie|secret|bearer|[A-Za-z0-9_-]{36,}',value,re.I):
        return ''
    return value[:160] if value.isprintable() else ''


def fields(row,*names):
    if isinstance(row,dict):
        for name in names:
            if row.get(name):
                return row[name]
    return None


def objects(value):
    stack=[value]
    for _ in range(2048):
        if not stack:
            return
        node=stack.pop()
        if isinstance(node,dict):
            yield node
            stack.extend(v for v in node.values() if isinstance(v,(list,dict)))
        elif isinstance(node,list):
            stack.extend(node[:100])


def addresses(value,depth=0):
    if depth>=5:
        return
    if isinstance(value,str):
        yield value
    elif isinstance(value,list):
        for row in value[:32]:
            yield from addresses(row,depth+1)
    elif isinstance(value,dict):
        yield from addresses(fields(value,'urlDefault','url','url_list','urlList','masterUrl',
                                    'contentUrl','play_addr','playAddr','stream','h264','h265'),depth+1)


def initial_state(value):
    # Work on complete JSON string tokens. Only bare undefined may stand for null.
    pieces=[]
    pos=0
    while pos<len(value):
        mark=value.find('"',pos)
        end=mark if mark!=-1 else len(value)
        pieces.append(re.sub(r'\bundefined\b','null',value[pos:end]))
        if mark==-1:
            break
        _,pos=json.decoder.scanstring(value,mark+1)
        pieces.append(value[mark:pos])
    return json.loads(''.join(pieces))


class Post(HTMLParser):
    def __init__(self,platform,identity):
        super().__init__()
        self.platform=platform
        self.identity=identity
        self.script=False
        self.tags={}
        self.title=''
        self.author=''
        self.video=''
        self.cover=''
        self.images=[]

    def handle_starttag(self,tag,attrs):
        if tag=='script':
            self.script=True
        elif tag=='meta':
            row=dict(attrs)
            key=row.get('property') or row.get('name')
            if key in ('og:title','og:video','og:video:url','og:video:secure_url','og:image','og:url','author'):
                self.tags[key]=row.get('content') or ''

    def handle_endtag(self,tag):
        if tag=='script':
            self.script=False

    def handle_data(self,value):
        if not self.script:
            return
        # Parse literal JSON only. No evaluation, script loading or identifier substitution.
        value=re.sub(r'^\s*(?:window\.)?(?:__INITIAL_STATE__|_ROUTER_DATA)\s*=\s*','',value).strip().rstrip(';')
        if not value.startswith(('{','[')):
            return
        try:
            document=(initial_state(value) if self.platform=='xiaohongshu' and 'undefined' in value
                      else json.loads(value))
        except (ValueError,RecursionError):
            return
        entries=objects(document)
        if self.platform=='xiaohongshu':
            notes=fields(fields(document,'note'),'noteDetailMap')
            if isinstance(notes,dict):
                entry=fields(notes.get(self.identity),'note')
                if not isinstance(entry,dict) or entry.get('noteId',self.identity)!=self.identity:
                    return
                entries=[dict(entry,noteId=self.identity)]
        for entry in entries:
            structured=entry.get('@type') in ('VideoObject','ImageObject','SocialMediaPosting')
            if structured:
                key=entry.get('identifier')
            elif self.platform=='douyin':
                key=fields(entry,'aweme_id','awemeId')
            else:
                key=entry.get('noteId')
            if str(key)!=self.identity:
                continue
            self.title=self.title or text(fields(entry,'name','title','desc'))
            self.author=self.author or text(fields(fields(entry,'author','user'),'nickname','name','nickName'))
            video=entry.get('video')
            source=fields(entry,'contentUrl') if structured else fields(video,'play_addr','playAddr','media','stream')
            if isinstance(source,dict) and 'stream' in source:
                source=source['stream']
            if structured and entry['@type']=='ImageObject':
                self.cover=self.cover or self.first(source)
            else:
                self.video=self.video or self.first(source)
            self.cover=self.cover or self.first(entry.get('thumbnailUrl') or fields(video,'cover','origin_cover'))
            pictures=fields(entry,'imageList','images')
            if isinstance(pictures,list) and not self.images:
                # Preserve original positions, including unavailable pictures.
                self.images=[self.first(p) for p in pictures[:32]]

    def first(self,value):
        return next((u for u in addresses(value) if approved(self.platform,u)),'')

    def describe(self):
        canonical=self.tags.get('og:url','')
        if canonical and approved(self.platform,canonical) and urlsplit(canonical).path.rstrip('/').split('/')[-1]==self.identity:
            self.video=self.video or self.first(fields(self.tags,'og:video:secure_url','og:video:url','og:video'))
            self.cover=self.cover or self.first(self.tags.get('og:image'))
            self.title=self.title or text(self.tags.get('og:title'))
            self.author=self.author or text(self.tags.get('author'))
        result={}
        if self.title:
            result['title']=self.title
        if self.author:
            result['author']=self.author
        if self.video or self.cover or self.images:
            result.update(video_available=bool(self.video),cover_available=bool(self.cover),
                          available_images=[i for i,u in enumerate(self.images,1) if u])
        return result

    def selected(self,kind,item):
        if kind=='image':
            return self.images[item-1] if 1<=item<=len(self.images) else ''
        return self.video if kind=='video' else self.cover
