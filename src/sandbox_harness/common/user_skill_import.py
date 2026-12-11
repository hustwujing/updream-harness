"""Bounded parsing and public-HTTPS fetching for untrusted private Skill content."""
from __future__ import annotations

import asyncio,ast,mimetypes,re,socket,ssl,zipfile
from io import BytesIO
from pathlib import PurePosixPath
from urllib.parse import urljoin,urlsplit

from sandbox_harness.common.db.user_skills import valid_user_skill_path
from sandbox_harness.common.security.network import normalize_host,public_address


ALLOWED_SUFFIXES={".md",".txt",".json",".yaml",".yml",".csv",".py",".pdf",".docx",
    ".xlsx",".pptx",".png",".jpg",".jpeg",".webp",".gif",".svg",".html",".css",
    ".js",".toml",".xml"}
FORBIDDEN_NAMES={"setup.py","sitecustomize.py","usercustomize.py"}
ARCHIVE_SUFFIXES={".zip",".tar",".gz",".bz2",".xz",".whl"}


def validate_user_skill_file(path:str,data:bytes,maximum:int)->str:
    if not valid_user_skill_path(path) or not data or len(data)>maximum:
        raise ValueError("user_skill_file_invalid")
    name=PurePosixPath(path).name.lower();suffix=PurePosixPath(path).suffix.lower()
    if name in FORBIDDEN_NAMES or suffix in ARCHIVE_SUFFIXES or suffix not in ALLOWED_SUFFIXES:
        raise ValueError("user_skill_file_type_forbidden")
    if suffix in {".md",".txt",".json",".yaml",".yml",".csv",".py",".svg",".html",
                  ".css",".js",".toml",".xml"}:
        try:text=data.decode("utf-8")
        except UnicodeDecodeError as exc:raise ValueError("user_skill_text_utf8_required") from exc
        if "\x00" in text:raise ValueError("user_skill_text_invalid")
        if suffix==".py":ast.parse(text,filename=path)
    return mimetypes.guess_type(path)[0] or "application/octet-stream"


def validate_user_skill_entry(data:bytes)->dict[str,str]:
    try:text=data.decode("utf-8")
    except UnicodeDecodeError as exc:raise ValueError("user_skill_entry_utf8_required") from exc
    match=re.match(r"^---\n(?P<header>.*?)\n---\n",text,re.DOTALL)
    if not match:raise ValueError("user_skill_frontmatter_required")
    values={}
    for line in match.group("header").splitlines():
        if ":" in line:
            key,value=line.split(":",1);values[key.strip()]=value.strip()
    if not values.get("name") or not values.get("description"):
        raise ValueError("user_skill_frontmatter_invalid")
    return {"name":values["name"][:120],"description":values["description"][:500]}


def unpack_user_skill(data:bytes,filename:str,*,max_archive_bytes:int,max_file_bytes:int,
                      max_unpacked_bytes:int,max_files:int)->list[tuple[str,bytes,str]]:
    if len(data)>max_archive_bytes:raise ValueError("user_skill_archive_too_large")
    if not (filename.lower().endswith(".zip") or data.startswith(b"PK\x03\x04")):
        path=PurePosixPath(filename).name
        return [(path,data,validate_user_skill_file(path,data,max_file_bytes))]
    result=[];total=0
    try:archive=zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile as exc:raise ValueError("user_skill_zip_invalid") from exc
    infos=[item for item in archive.infolist() if not item.is_dir()]
    if not infos or len(infos)>max_files:raise ValueError("user_skill_file_count_limit")
    parts=[PurePosixPath(item.filename).parts for item in infos]
    if any(PurePosixPath(item.filename).is_absolute() or any(
            part in {"",".",".."} for part in value) for item,value in zip(infos,parts)):
        raise ValueError("user_skill_file_invalid")
    prefix=(parts[0][0] if parts and all(len(value)>1 and value[0]==parts[0][0]
        for value in parts) else "")
    seen=set()
    for info in infos:
        mode=(info.external_attr>>16)&0o170000
        if info.flag_bits&1 or mode in {0o120000,0o060000,0o020000}:
            raise ValueError("user_skill_zip_entry_forbidden")
        path=PurePosixPath(*PurePosixPath(info.filename).parts[1:]).as_posix() if prefix else PurePosixPath(info.filename).as_posix()
        folded=path.casefold()
        if folded in seen:raise ValueError("user_skill_path_conflict")
        if info.file_size>max_file_bytes or total+info.file_size>max_unpacked_bytes:
            raise ValueError("user_skill_unpacked_size_limit")
        if info.compress_size and info.file_size/info.compress_size>200:
            raise ValueError("user_skill_compression_ratio_limit")
        content=archive.read(info);total+=len(content)
        if len(content)!=info.file_size or total>max_unpacked_bytes:
            raise ValueError("user_skill_unpacked_size_limit")
        seen.add(folded)
        result.append((path,content,validate_user_skill_file(path,content,max_file_bytes)))
    return sorted(result)


async def fetch_public_https(url:str,*,maximum:int,redirects:int=3)->tuple[bytes,str,str]:
    current=url
    for _ in range(redirects+1):
        parsed=urlsplit(current)
        if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("user_skill_url_invalid")
        port=parsed.port or 443
        if port!=443:raise ValueError("user_skill_url_port_forbidden")
        host=normalize_host(parsed.hostname)
        rows=await asyncio.get_running_loop().getaddrinfo(host,port,type=socket.SOCK_STREAM)
        addresses=list(dict.fromkeys(row[4][0] for row in rows))[:16]
        if not addresses or any(not public_address(value) for value in addresses):
            raise ValueError("user_skill_url_not_public")
        last=None
        for address in addresses:
            try:
                reader,writer=await asyncio.wait_for(asyncio.open_connection(address,port,
                    ssl=ssl.create_default_context(),server_hostname=parsed.hostname),10)
                break
            except (OSError,TimeoutError) as exc:last=exc
        else:raise ConnectionError("user_skill_url_unavailable") from last
        target=(parsed.path or "/")+("?"+parsed.query if parsed.query else "")
        writer.write((f"GET {target} HTTP/1.1\r\nHost: {parsed.hostname}\r\n"
            "User-Agent: UpdreamSkillImporter/1\r\nAccept: */*\r\nConnection: close\r\n\r\n").encode())
        await writer.drain();header=await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"),20)
        if len(header)>64*1024:raise ValueError("user_skill_url_headers_too_large")
        lines=header.decode("iso-8859-1").split("\r\n");status=int(lines[0].split()[1])
        headers={key.strip().lower():value.strip() for line in lines[1:] if ":" in line
            for key,value in [line.split(":",1)]}
        if status in {301,302,303,307,308}:
            writer.close();await writer.wait_closed();location=headers.get("location")
            if not location:raise ValueError("user_skill_url_redirect_invalid")
            current=urljoin(current,location);continue
        if status!=200:raise ValueError("user_skill_url_http_error")
        length=headers.get("content-length")
        if length and int(length)>maximum:raise ValueError("user_skill_url_too_large")
        body=bytearray()
        if headers.get("transfer-encoding","").lower()=="chunked":
            while True:
                line=await asyncio.wait_for(reader.readline(),20)
                try:size=int(line.split(b";",1)[0].strip(),16)
                except ValueError as exc:raise ValueError("user_skill_url_chunk_invalid") from exc
                if size==0:
                    await reader.readuntil(b"\r\n");break
                if len(body)+size>maximum:raise ValueError("user_skill_url_too_large")
                body.extend(await asyncio.wait_for(reader.readexactly(size),20))
                if await reader.readexactly(2)!=b"\r\n":raise ValueError("user_skill_url_chunk_invalid")
        else:
            while chunk:=await asyncio.wait_for(reader.read(min(64*1024,maximum+1-len(body))),20):
                body.extend(chunk)
                if len(body)>maximum:raise ValueError("user_skill_url_too_large")
        writer.close();await writer.wait_closed()
        filename=PurePosixPath(urlsplit(current).path).name or "imported-file"
        return bytes(body),filename,headers.get("content-type","").split(";",1)[0]
    raise ValueError("user_skill_url_redirect_limit")
