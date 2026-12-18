"""Public thumbnail cache: foreground requests take priority over background card downloads."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import queue
import re
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

KEY=re.compile(r"^[0-9a-f]{64}$")
MAX_FILE=2*1024*1024
MAX_BYTES=128*1024*1024
MAX_FILES=512

def reference(path,identity):
    if not isinstance(path,str):return None
    p=urllib.parse.urlsplit(path);decoded=urllib.parse.unquote(p.path)
    if p.scheme or p.netloc or p.query or p.fragment or not decoded.startswith("/assets/intl/") or "\\" in decoded or ".." in decoded.split("/"):return None
    if not decoded.endswith(".png") or not (decoded.endswith("_thumbnail.png") or "/Image/Jacket/small/" in decoded):return None
    release=identity["releaseId"]
    if not re.fullmatch(r"r-[0-9a-f]{20}",release):return None
    address="https://haneoka.org"+urllib.parse.quote(decoded,safe="/()")+"?release="+release
    key=hashlib.sha256((address+identity["sourceId"]).encode()).hexdigest()
    return {"key":key,"url":address,"releaseId":release,"sourceId":identity["sourceId"]}

def asset_path(ref):
    return urllib.parse.urlsplit(ref["url"]).path

def png(raw):
    if not 45<=len(raw)<=MAX_FILE or raw[:8]!=b"\x89PNG\r\n\x1a\n":raise ValueError("不是有效的小尺寸 PNG")
    pos=8;dimensions=None;ended=False;has_data=False
    while pos<len(raw):
        if pos+12>len(raw):raise ValueError("PNG 截断")
        size=struct.unpack_from(">I",raw,pos)[0];tag=raw[pos+4:pos+8];end=pos+12+size
        if end>len(raw) or zlib.crc32(raw[pos+4:pos+8+size])&0xffffffff!=struct.unpack_from(">I",raw,pos+8+size)[0]:raise ValueError("PNG 完整性校验失败")
        if pos==8:
            if tag!=b"IHDR" or size!=13:raise ValueError("PNG 头无效")
            dimensions=struct.unpack_from(">II",raw,pos+8)
            if any(not 0<n<=1024 for n in dimensions):raise ValueError("图片尺寸超过缩略图限制")
        if tag==b"IDAT":has_data=True
        if tag in (b"acTL",b"fcTL",b"fdAT"):raise ValueError("只缓存静态缩略图")
        if tag==b"IEND":ended=size==0 and end==len(raw);break
        pos=end
    if not ended or not has_data:raise ValueError("PNG 未完整结束")
    return dimensions

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError("图片来源重定向，已拒绝")

def download(ref):
    # Only an internally generated, pinned catalog reference reaches this transport.
    request=urllib.request.Request(ref["url"],headers={"User-Agent":"OurNotes-Team-Up/0.3 (on-demand cached thumbnails)","Accept-Encoding":"identity"})
    start=time.monotonic()
    with urllib.request.build_opener(NoRedirect).open(request,timeout=6) as response:
        if response.headers.get_content_type()!="image/png":raise ValueError("来源未返回 PNG")
        headers={k.lower():v for k,v in response.headers.items()}
        if headers.get("x-haneoka-release-id")!=ref["releaseId"] or headers.get("x-haneoka-source-id")!=ref["sourceId"]:raise ValueError("图片发布身份不匹配")
        chunks=[];count=0
        while True:
            part=response.read(min(65536,MAX_FILE+1-count))
            if not part:break
            chunks.append(part);count+=len(part)
            if count>MAX_FILE or time.monotonic()-start>10:raise ValueError("图片下载超过预算")
        raw=b"".join(chunks)
    png(raw)
    return raw,{"etag":headers.get("etag"),"cacheControl":headers.get("cache-control")}

class MediaCache:
    def __init__(self,directory,transport=download,*,maximum=MAX_BYTES,files=MAX_FILES):
        self.directory=Path(directory);self.directory.mkdir(parents=True,exist_ok=True)
        self.transport=transport;self.maximum=maximum;self.files=files
        self.lock=threading.RLock();self.queue=queue.Queue(maxsize=24)
        self.entries={};self.pending={};self.failures={};self.generation=0;self.backoff=0
        self.stop=threading.Event();self.downloads=0;self.hits=0
        for path in self.directory.glob("*.json"):
            if not KEY.fullmatch(path.stem) or path.is_symlink():continue
            try:
                if path.stat().st_size>16384:continue
                meta=json.loads(path.read_bytes());body=self.directory/(path.stem+".png")
                if body.is_symlink() or body.stat().st_size!=meta["bytes"]:continue
                media_path=asset_path(meta)
                expected=reference(media_path,meta)
                if not expected or expected["key"]!=path.stem or expected["url"]!=meta["url"]:continue
                saved=body.stat().st_mtime_ns
                self.entries[path.stem]=dict(meta,receiptBytes=path.stat().st_size,access=saved,saved=saved,assetPath=media_path)
            except (OSError,ValueError,KeyError,TypeError):continue
        for path in self.directory.iterdir():
            if KEY.fullmatch(path.stem) and path.suffix in (".png",".json",".tmp") and path.stem not in self.entries and not path.is_symlink():path.unlink()
        ordered=sorted(self.entries,key=lambda k:self.entries[k]["access"])
        for index,key in enumerate(ordered):self.entries[key]["access"]=index-len(ordered)
        self.trim()
        self.warm={};self.helper=None;self.preload_errors=0
        self.thread=threading.Thread(target=self.work,daemon=True);self.thread.start()
    def stats(self):
        with self.lock:
            # Include receipts in actual disk usage; never enumerate outside this cache.
            disk=sum(p.stat().st_size for p in self.directory.iterdir() if p.is_file() and not p.is_symlink())
            return {"bytes":disk,"imageBytes":sum(v["bytes"] for v in self.entries.values()),"files":len(self.entries),
                "limitBytes":self.maximum,"limitFiles":self.files,"pending":len(self.pending),"generation":self.generation,
                "downloads":self.downloads,"cacheHits":self.hits}
    def remove(self,key):
        for suffix in (".png",".json",".tmp"):
            p=self.directory/(key+suffix)
            if not p.is_symlink():p.unlink(missing_ok=True)
        self.entries.pop(key,None)
    def trim(self,reserve=0):
        while self.entries and (sum(v["bytes"]+v["receiptBytes"] for v in self.entries.values())+reserve>self.maximum or len(self.entries)+(1 if reserve else 0)>self.files):
            self.remove(min(self.entries,key=lambda k:self.entries[k]["access"]))
    def read_cached(self,key):
        try:
            raw=(self.directory/(key+".png")).read_bytes();meta=self.entries[key]
            if hashlib.sha256(raw).hexdigest()!=meta["sha256"]:raise ValueError("缓存摘要不符")
            png(raw);meta["access"]=time.monotonic();self.hits+=1
            return raw
        except (OSError,ValueError,KeyError):
            self.remove(key)
            return None
    def get(self,ref):
        key=ref["key"]
        with self.lock:
            if key in self.entries:
                if self.entries[key]["url"]!=ref["url"]:self.remove(key)
                else:
                    raw=self.read_cached(key)
                    if raw is not None:return 200,raw
            # Card/artwork path, including variant, must match exactly. Serve
            # a verified older thumbnail while refreshing the pinned release.
            previous=sorted((k for k,v in self.entries.items() if v["assetPath"]==asset_path(ref)),
                            key=lambda k:self.entries[k]["saved"],reverse=True)
            fallback=next((image for k in previous if (image:=self.read_cached(k)) is not None),None)
            now=time.monotonic()
            until,temporary=self.failures.get(key,(0,False))
            if until<=now and self.backoff<=now and key not in self.pending:
                try:self.queue.put_nowait((dict(ref),self.generation));self.pending[key]=self.generation
                except queue.Full:pass
            if fallback is not None:return 200,fallback
            if until>now and not temporary:return 404,{"error":"图片暂不可用，已显示占位"}
            return 202,{"retryAfterMs":2000 if self.backoff>now or until>now or key not in self.pending else 800}
    def preload(self,catalog):
        with self.lock:
            # Queue card art only. Visible rows always use the foreground queue.
            refs=[catalog.media[url.rsplit('/',1)[-1]] for group in catalog.cards.values()
                  for card in group.values() if (url:=card.get('thumbnail'))]
            self.preload_errors=0
            self.warm={r['key']:r for r in reversed(refs) if r['key'] not in self.entries}
            if self.warm and not self.helper:
                self.helper=threading.Thread(target=self.work,daemon=True)
                self.helper.start()

    def work(self):
        while not self.stop.is_set():
            background=False
            try:ref,generation=self.queue.get(timeout=.1)
            except queue.Empty:
                with self.lock:
                    if not self.warm or self.backoff>time.monotonic():continue
                    background=True
                    key,ref=self.warm.popitem()
                    if key in self.entries or key in self.pending or key in self.failures:continue
                    generation=self.generation
                    self.pending[key]=generation
            key=ref["key"]
            with self.lock:
                if generation!=self.generation:continue
                if self.backoff>time.monotonic():
                    self.pending.pop(key,None);continue
            try:
                raw,headers=self.transport(ref);dimensions=png(raw)
                with self.lock:
                    if generation!=self.generation or self.stop.is_set():continue
                    if len(raw)>self.maximum:raise ValueError("单图超过缓存容量")
                    meta={"url":ref["url"],"releaseId":ref["releaseId"],"sourceId":ref["sourceId"],"bytes":len(raw),
                        "sha256":hashlib.sha256(raw).hexdigest(),"dimensions":dimensions,"headers":headers}
                    receipt=json.dumps(meta).encode("utf-8")
                    if len(raw)+len(receipt)>self.maximum:raise ValueError("图片与来源记录超过缓存容量")
                    body=self.directory/(key+".png")
                    temporary=self.directory/(key+".tmp");temporary.write_bytes(raw);temporary.replace(body)
                    temporary.write_bytes(receipt);temporary.replace(self.directory/(key+".json"))
                    media_path=asset_path(ref)
                    for old in [k for k,v in self.entries.items() if k!=key and v["assetPath"]==media_path]:
                        self.remove(old)
                    self.trim(len(raw)+len(receipt))
                    self.entries[key]=dict(meta,receiptBytes=len(receipt),access=time.monotonic(),saved=body.stat().st_mtime_ns,
                                           assetPath=media_path)
                    self.failures.pop(key,None);self.downloads+=1
                    self.preload_errors=0
            except (OSError,ValueError) as error:
                with self.lock:
                    if generation==self.generation:
                        code=error.code if isinstance(error,urllib.error.HTTPError) else None
                        if background:self.preload_errors+=1
                        if code in (401,403) or self.preload_errors>=3:self.warm.clear()
                        retryable=(code is not None and (code in (408,429) or code>=500)) or (code is None and isinstance(error,OSError))
                        self.failures[key]=(time.monotonic()+(8 if retryable else 120),retryable)
                        if len(self.failures)>256:self.failures.pop(next(iter(self.failures)))
                        if isinstance(error,urllib.error.HTTPError) and error.code in (429,503):
                            try:delay=max(30,min(300,int(error.headers.get("Retry-After","60"))))
                            except ValueError:delay=60
                            self.backoff=time.monotonic()+delay
            finally:
                with self.lock:
                    if self.pending.get(key)==generation:self.pending.pop(key,None)
    def clear(self):
        with self.lock:
            self.warm.clear();self.generation+=1;self.pending.clear();self.failures.clear();self.backoff=0
            while True:
                try:self.queue.get_nowait()
                except queue.Empty:break
            # Only flat hash-named files belonging to this cache, no recursive deletion.
            for p in self.directory.iterdir():
                if KEY.fullmatch(p.stem) and p.suffix in (".png",".json",".tmp") and not p.is_symlink():p.unlink()
            self.entries.clear()
            return self.stats()
    def close(self):
        self.stop.set()
        if self.helper:self.helper.join(.25)
