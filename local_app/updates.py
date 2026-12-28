"""Serial public JSON updates, immutable bundles and atomic activation. No credentials."""
from __future__ import annotations
import gzip
import hashlib
import io
import json
import re
from pathlib import Path
import threading
import time
import urllib.parse
import urllib.request
import uuid
import urllib.error
import psutil
from local_app.data import Catalog, DATA_SHA, MODEL_SHA
from local_app.timeline import RemoteClock
from local_app.compatibility import OPTIONAL_EMPTY_TABLES, REVIEWED_RULES
from local_app.rule_extensions import preserves, leader_reference

BUILD="https://storage.bdon.moe/moenotes/music-data/build.json"
IDENTITY="https://haneoka.org/api/v1/servers/intl/release?projection=identity"
CLIENT="https://haneoka.org/game-client/intl/manifest.json"
HOSTS={"storage.bdon.moe","haneoka.org","api.github.com","raw.githubusercontent.com"}

class SourcesPending(ValueError):pass

def sha(raw):return hashlib.sha256(raw).hexdigest()
def write_json(path,value):
    tmp=path.with_suffix(".tmp");tmp.write_text(json.dumps(value,ensure_ascii=False),encoding="utf-8");tmp.replace(path)
def url(base,ref=""):
    value=urllib.parse.urljoin(base,ref);p=urllib.parse.urlsplit(value)
    if p.scheme!="https" or p.hostname not in HOSTS or p.username or p.password or p.port not in (None,443):
        raise ValueError("更新来源不在已审核的 HTTPS 公开站点中")
    return value
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError("更新来源重定向，需重新审核")

def download(address,maximum):
    address=url(address);start=time.monotonic()
    request=urllib.request.Request(address,headers={"Accept-Encoding":"identity","Cache-Control":"no-cache",
        "User-Agent":"OurNotes-Team-Up/0.3 (local public-data check; no accounts)"})
    with urllib.request.build_opener(NoRedirect).open(request,timeout=15) as response:
        # Socket timeout alone does not bound a slow stream's total duration.
        chunks=[];size=0
        while True:
            chunk=response.read(min(65536,maximum+1-size))
            if not chunk:break
            chunks.append(chunk);size+=len(chunk)
            if size>maximum or time.monotonic()-start>25:raise ValueError("更新响应超过大小或时间限制")
        raw=b"".join(chunks);headers=dict(response.headers)
    if raw[:2]==b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:raw=stream.read(maximum+1)
    if len(raw)>maximum:raise ValueError("更新解压后超过限制")
    return raw,headers,time.monotonic()-start

class Store:
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True);self.recovery=None
    def load(self):
        for name in ("active","previous"):
            pointer=self.root/(name+".json")
            if not pointer.exists():continue
            try:
                entry=json.loads(pointer.read_bytes());key=entry["bundle"]
                if len(key)!=64 or any(c not in "0123456789abcdef" for c in key):raise ValueError("无效版本指针")
                result=Catalog(self.root/key)
                if name=="previous":
                    self.recovery="当前缓存校验失败，已回滚上一份有效资料";write_json(self.root/"active.json",entry)
                return result
            except (OSError,ValueError,KeyError,TypeError):self.recovery="更新缓存无效，已保留或恢复已审核资料"
        return Catalog()
    def commit(self,catalog):
        active=self.root/"active.json"
        if active.exists():write_json(self.root/"previous.json",json.loads(active.read_bytes()))
        write_json(active,{"bundle":catalog.path.parent.name,"datasetId":catalog.data_sha})
    def prune(self):
        """Keep active and previous bundles. Touch only our flat, private, hash-named files."""
        keep={json.loads(p.read_bytes())["bundle"] for p in [self.root/"active.json",self.root/"previous.json"] if p.exists()}
        known={"music-build.json","replay-manifest.json","deck-data.json","identity.json","metadata.json","game-client-manifest.json","bundle.json","public-build.json","public-master-manifest.json"}
        root=self.root.resolve()
        for folder in self.root.iterdir():
            if len(folder.name)!=64 or any(c not in "0123456789abcdef" for c in folder.name) or folder.name in keep:continue
            if folder.is_symlink() or not folder.is_dir() or folder.resolve().parent!=root:continue
            files=list(folder.iterdir())
            if any(f.name not in known or not f.is_file() or f.is_symlink() or f.resolve().parent!=folder.resolve() for f in files):continue
            for f in files:f.unlink()
            folder.rmdir()

class Updater:
    def __init__(self,app,store,transport=download,*,catalog_only=False):
        self.app=app;self.store=store;self.transport=transport;self.clock=RemoteClock()
        self.catalog_only=catalog_only;self.prepared=None
        self.lock=threading.Lock();self.stop=threading.Event();self.last=None;self.thread=None
        self.next_check=None;self.pending_checks=0
        self.clock_thread=None
        self.status={"phase":"idle","message":store.recovery or "启动后检查公开资料版本；离线时可继续使用已校验缓存", "revision":0}
        clock_file=self.store.root/'clock.json'
        if clock_file.is_file():
            try:self.clock.restore(json.loads(clock_file.read_bytes()))
            except (OSError,ValueError):pass  # A disposable cache never prevents startup.
    def state(self):
        with self.lock:return dict(self.status)
    def set(self,phase,message,**extra):
        if phase in ('updated','current','prepared'):
            extra.setdefault('updateKind',None)
            extra.update(details=None,retryAfterSeconds=1800)
        with self.lock:self.status.update(phase=phase,message=message,**extra)
    def check(self):
        with self.lock:
            if self.thread and self.thread.is_alive():return dict(self.status)
            if self.status.get('updateKind')=='rate-limited' and self.next_check and time.monotonic()<self.next_check:
                return dict(self.status)
            if self.last is not None and time.monotonic()-self.last<15:return dict(self.status)
            self.last=time.monotonic();self.status.update(phase="checking",message="正在检查公开资料版本…",updateKind=None,details=None,retryAfterSeconds=1800)
            self.refresh_clock()
            self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
            return dict(self.status)
    def start(self):
        # Also repair a library left pending by an earlier version, even offline.
        if not self.catalog_only and hasattr(self.app,'account_sync'):
            with self.app.gate, self.app.lock:
                self.app.account_sync.auto_rematch()
        if not self.reuse_recent_check():self.check()
        def periodic():
            while not self.stop.wait(30):
                if self.next_check is not None and time.monotonic()>=self.next_check:self.check()
        threading.Thread(target=periodic,daemon=True).start()
    def reuse_recent_check(self):
        """Resume an active cooldown or reuse a successful same-catalog check."""
        try:
            record=json.loads((self.store.root/'last-check.json').read_bytes())
            age=time.monotonic()-record['checkedMonotonic']
            catalog=self.app.catalog
            status=record['status']
            if (status.get('updateKind')=='rate-limited' and abs(record['bootTime']-psutil.boot_time())<=1
                    and 0<=age<status['retryAfterSeconds']):
                self.next_check=time.monotonic()+status['retryAfterSeconds']-age
                self.set('retained',status['message'],updateKind='rate-limited',details=status['details'],
                         retryAfterSeconds=status['retryAfterSeconds'],revision=1)
                return True
            if (abs(record['bootTime']-psutil.boot_time())>1 or not 0<=age<1800
                    or record['status']['phase'] not in ('current','updated')
                    or record['datasetId']!=catalog.data_sha or record['identity']!=catalog.identity
                    or self.clock.now() is None):return False
            self.next_check=time.monotonic()+1800-age
            self.set('current','已复用近期资料检查与校时，可直接配队',revision=1)
            return True
        except (OSError,ValueError,KeyError,TypeError):return False
    def refresh_clock(self):
        # Clock availability must not wait for GitHub, chart downloads or a search
        # holding the activation gate. Keep this small request independent.
        if self.clock_thread and self.clock_thread.is_alive():return
        def calibrate():
            try:
                address=BUILD+'?clock='+uuid.uuid4().hex
                raw,headers,elapsed=self.transport(address,1024**2)
                if self.stop.is_set():return
                if json.loads(raw).get('format')!='moenotes.music-data-build/1':return
                self.clock.observe(headers,address,elapsed)
                write_json(self.store.root/'clock.json',self.clock.snapshot())
                with self.lock:self.status['revision']+=1
            except (OSError,ValueError,KeyError,TypeError,OverflowError):pass
        self.clock_thread=threading.Thread(target=calibrate,daemon=True);self.clock_thread.start()
    def yield_to_search(self):
        # The active catalog stays immutable while a candidate is prepared.
        # Give the foreground job priority between small fetch/convert steps.
        while not self.catalog_only and self.app.gate.locked():
            if self.stop.wait(.15):raise ValueError('已停止资料更新')
    def activate(self,stage,manifest):
        write_json(stage/'bundle.json',manifest)
        candidate=Catalog(stage)
        active=self.app.catalog
        if active.manifest:
            # Protect extensions learned after the shipped baseline as well.
            # Isolated card-only rules may disappear in a corrected publication.
            for name in REVIEWED_RULES['extensions']:
                isolated=active.isolated_rules.get(name, ())
                incoming=candidate.data['master'][name]
                if name == 'MasterLeaderSkillEffect':
                    incoming=leader_reference(candidate.data['master'],active.data['master'][name],REVIEWED_RULES['retiredLeaderRange'])
                if not preserves(incoming, active.data['master'][name], isolated):
                    raise ValueError('规则表变化，已有记录被修改或删除：'+name)
        key=sha((manifest['dataSha256']+manifest['metadataSha256']).encode());destination=self.store.root/key
        if not destination.exists():stage.rename(destination)
        candidate=Catalog(destination)
        if self.catalog_only:
            self.prepared=candidate;self.set('prepared','游戏资料已检查完成，正在检查卡库…');return
        self.set('waiting','资料已检查完成，等待当前配队结束后启用…')
        while not self.app.gate.acquire(timeout=.2):
            if self.stop.is_set():return
        try:
            if self.stop.is_set():return
            if candidate.data_sha==self.app.catalog.data_sha and candidate.metadata_sha==self.app.catalog.metadata_sha and candidate.identity==self.app.catalog.identity:
                self.set('current','游戏资料已是最新',revision=self.state()['revision']+1);return
            rebound=candidate.rebind(self.app.report)
            validation=self.app.validate(rebound,catalog=candidate)
            if not validation['ready']:raise ValueError('新版资料要求尚未取得的真实养成，已保留旧版')
            candidate.accept_native_options(validation)
            with self.app.lock:
                write_json(self.app.report_path,rebound)
                try:self.store.commit(candidate)
                except Exception:
                    write_json(self.app.report_path,self.app.report);raise
                self.app.catalog=candidate;self.app.report=rebound;self.app.validation=validation
                if self.app.job and self.app.job['status']=='completed':
                    self.app.job['previousData']=True
                else:self.app.job=None
                matched=self.app.account_sync.auto_rematch() if hasattr(self.app,'account_sync') else 0
                validation=self.app.validation
            if hasattr(self.app,'media'):self.app.media.preload(candidate)
            missing=candidate.data['provenance'].get('publicProjection',{}).get('missingScoreIds',[])
            excluded={(kind,row['id']) for pool in validation.get('cardPools',{}).values()
                      for kind,group in pool.items() for row in group['excluded']}
            message='游戏资料已更新'
            if matched:message+=f'，已自动匹配 {matched} 项养成'
            if missing:message+=f'，{len(missing)} 张谱面待公开'
            if excluded:message+=f'，{len(excluded)} 张卡因规则尚未支持或资料不全在部分或全部模式暂不参算'
            partial=any(candidate.isolated_rules.values())
            if partial and not excluded:message+='，部分新增技能尚未支持，相关卡牌暂不参算'
            self.set('updated',message,updateKind='partial-content' if partial or missing or excluded else None,
                     revision=self.state()['revision']+1)
            try:self.store.prune()
            except OSError:pass
        finally:self.app.gate.release()
    def public_candidate(self,stage,client=None,identity=None):
        """Rebuild from independently pinned public inputs when the prebuilt deck lags."""
        from local_app.public_builder import PublicRead,generate,FORMAT,MasterPending
        reader=PublicRead(self.store.root/'public-cache',self.transport,self.stop,lambda message:self.set('checking',message),
                          wait_for_idle=self.yield_to_search)
        self.public_receipts=reader.receipts
        def fetch(address,name,**kwargs):
            raw=reader.get(address,12*1024**2,**kwargs);(stage/name).write_bytes(raw)
            # A later content refusal must not discard an already valid HTTPS clock.
            receipt=reader.receipts[-1]
            if not receipt['cacheHit']:
                try:self.clock.observe(receipt['headers'],receipt['url'],receipt['elapsedSeconds'])
                except (ValueError,TypeError,OverflowError):pass
            return json.loads(raw)
        if client is None:
            doc=fetch(IDENTITY,'identity.json',cache=False)
            if doc.get('schema')!='haneoka-resource-release-identity-v1' or doc.get('server')!='intl':raise ValueError('公开资料区服身份无效')
            identity={k:doc[k] for k in ('server','releaseId','sourceId')}
            if not re.fullmatch('r-[a-f0-9]{20}',identity['releaseId']):raise ValueError('公开发布身份无效')
            client=fetch(CLIENT,'game-client-manifest.json',cache=False)
            headers={k.lower():v for k,v in reader.receipts[-1]['headers'].items()}
            if client.get('sourceId')!=identity['sourceId'] or headers.get('x-haneoka-release-id')!=identity['releaseId']:
                doc=fetch(IDENTITY+'&refresh='+uuid.uuid4().hex,'identity.json',cache=False)
                if doc.get('schema')!='haneoka-resource-release-identity-v1' or doc.get('server')!='intl':raise ValueError('公开资料区服身份无效')
                identity={k:doc[k] for k in ('server','releaseId','sourceId')}
            if headers.get('x-haneoka-release-id')!=identity['releaseId'] or headers.get('x-haneoka-source-id')!=identity['sourceId']:raise SourcesPending('公开资料正在切换版本')
        if client.get('schema')!='haneoka-game-client-v1' or client.get('server')!='intl' or client.get('sourceId')!=identity['sourceId']:raise SourcesPending('公开资料正在切换版本')
        metadata=fetch('https://haneoka.org/api/v1/team-builder/intl?release='+identity['releaseId'],'metadata.json',identity=identity)
        if metadata.get('identity')!=identity:raise ValueError('名称资料与发布身份不匹配')
        active=self.app.catalog;previous=active.manifest or {};p=active.data['provenance']
        if previous.get('producer')==FORMAT and p['master']['version']==client['master']['systemVersion'] and previous['resourceVersion']==client['addressables']['catalogHash']:
            # Reuse only a fully verified projection of exactly the same Master AND resources.
            # A new website release ID alone does not change charts or timing metadata.
            (stage/'deck-data.json').write_bytes(active.raw)
            proof=(active.path.parent/'public-build.json').read_bytes();(stage/'public-build.json').write_bytes(proof)
            manifest={**previous,'identity':identity,'metadataSha256':sha((stage/'metadata.json').read_bytes()),'receipts':reader.receipts}
        else:
            self.set('checking','正在准备新版游戏资料，首次更新需要几分钟…')
            try:manifest=generate(stage,client,identity,metadata,reader,previous=active)
            except MasterPending as e:raise SourcesPending(str(e)) from e
        reader.prune();self.activate(stage,manifest)
    def public_git_candidate(self,stage):
        """Public Git Master + pinned public DTO/charts; no refused manifest."""
        from local_app.public_builder import PUBLIC_FORMAT,PublicRead,generate,latest_master_commit,MasterPending
        reader=PublicRead(self.store.root/'public-cache',self.transport,self.stop,lambda m:self.set('checking',m),
                          wait_for_idle=self.yield_to_search)
        self.public_receipts=reader.receipts
        raw=reader.get(IDENTITY,1024**2,cache=False)
        doc=json.loads(raw)
        if doc.get('schema')!='haneoka-resource-release-identity-v1' or doc.get('server')!='intl':raise ValueError('公开资料区服身份无效')
        identity={k:doc[k] for k in ('server','releaseId','sourceId')}
        if not re.fullmatch('r-[a-f0-9]{20}',identity['releaseId']):raise ValueError('公开发布身份无效')
        receipt=reader.receipts[-1]
        try:self.clock.observe(receipt['headers'],receipt['url'],receipt['elapsedSeconds'])
        except (ValueError,TypeError,OverflowError):pass
        (stage/'identity.json').write_bytes(raw)
        commit=latest_master_commit(reader)
        active=self.app.catalog
        # The upstream release ID is immutable, and Catalog has already
        # verified the local metadata checksum during startup.
        if ((active.manifest or {}).get('producer')==PUBLIC_FORMAT and active.identity==identity
                and active.data['provenance']['publicProjection']['masterCommit']==commit
                and not active.data['provenance']['publicProjection'].get('missingScoreIds')
                and any(v.get('musicTitle') for v in active.metadata.get('songs',{}).values())):
            self.public_git_clock(reader)
            if self.catalog_only:
                self.prepared=active;self.set('prepared','游戏资料已检查完成，正在检查卡库…')
            else:
                self.set('current','游戏资料已是最新',revision=self.state()['revision']+1)
            return
        try:
            raw=reader.get('https://haneoka.org/api/v1/team-builder/intl?release='+identity['releaseId'],12*1024**2,identity=identity)
        except (urllib.error.URLError, TimeoutError) as error:
            if isinstance(error,urllib.error.HTTPError) and error.code in (401,403,429):raise
            # Only presentation data is optional. Chart/audio requests below
            # still require the pinned public release and its response identity.
            metadata={'schema':'haneoka-team-builder-data-v1','identity':identity}
            write_json(stage/'metadata.json',metadata)
        else:
            metadata=json.loads(raw)
            if metadata.get('identity')!=identity:raise ValueError('卡牌资料与发布版本不匹配')
            (stage/'metadata.json').write_bytes(raw)
        self.set('checking','正在准备游戏资料，下载完成后会自动启用…')
        try:
            manifest=generate(stage,None,identity,metadata,reader,commit=commit,previous=active)
        except MasterPending as error:raise SourcesPending(str(error)) from error
        self.public_git_clock(reader)
        reader.prune();self.activate(stage,manifest)

    def public_git_clock(self,reader):
        if self.clock.now() is None and not self.stop.is_set() and not (self.clock_thread and self.clock_thread.is_alive()):
            try:
                address=BUILD+'?clock='+uuid.uuid4().hex
                raw=reader.get(address,1024**2,cache=False)
                receipt=reader.receipts[-1]
                if json.loads(raw).get('format')=='moenotes.music-data-build/1':
                    self.clock.observe(receipt['headers'],address,receipt['elapsedSeconds'])
            except (OSError,ValueError,KeyError,TypeError,OverflowError):pass
    def run(self):
        receipts=[];total=0;started=time.monotonic();self.public_receipts=[]
        def get(address,name,maximum=1024*1024,expected=None,cached=None):
            nonlocal total
            if self.stop.is_set():raise ValueError("已停止更新")
            if time.monotonic()-started>90:raise ValueError("本次更新超过总时间预算")
            cache_hit=False
            if cached is not None and expected and cached.is_file():
                raw=cached.read_bytes()
                cache_hit=sha(raw)==expected["sha256"] and ("bytes" not in expected or len(raw)==expected["bytes"])
            if cache_hit:headers={"X-Local-Verified-Cache":"1"};elapsed=0
            else:
                raw,headers,elapsed=self.transport(url(address),maximum);total+=len(raw)
            if len(raw)>maximum or total>30*1024*1024:raise ValueError("更新总大小超出限制")
            if expected and (sha(raw)!=expected["sha256"] or ("bytes" in expected and len(raw)!=expected["bytes"])):
                raise ValueError("公开数据摘要或长度校验失败")
            value=json.loads(raw);(stage/name).write_bytes(raw)
            receipts.append({"url":address,"file":name,"sha256":sha(raw),"bytes":len(raw),"cacheHit":cache_hit,
                "headers":{k:v for k,v in headers.items() if k.lower() in {"date","age","etag","x-haneoka-release-id","x-haneoka-source-id"}}})
            return value,headers,elapsed
        stage=self.store.root/("staging-"+uuid.uuid4().hex);stage.mkdir()
        try:
            if (self.app.catalog.manifest or {}).get('producer') in ('ournotes-public-projection/1','ournotes-public-git-projection/1'):
                self.public_git_candidate(stage);return
            build,bh,bt=get(BUILD,"music-build.json")
            if build.get("format")!="moenotes.music-data-build/1":raise ValueError("公开构建格式不支持")
            # The identity CDN may return an aged document. A fresh public build response
            # provides an independent HTTPS clock; stale responses never override it.
            try:self.clock.observe(bh,BUILD,bt)
            except (ValueError,TypeError,OverflowError):pass
            # A fresh HTTPS clock remains useful even when the rule version is
            # unsupported. Reject those rules before fetching large chart bundles.
            resource=build['inputs']['resourceVersion']
            if not isinstance(resource,str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,160}',resource):raise ValueError('公开资源版本格式不支持')
            # Resource revisions may add cards without changing the model. Full
            # schema/rule fingerprints and independent native checks below decide
            # compatibility; a resource version string alone is never approval.
            ref=build["replay"]
            if ref.get("format")!="nnnotes.replay-manifest/1":raise ValueError("谱面清单格式不支持")
            replay_url=url(BUILD,ref["manifestUrl"])
            replay,_,_=get(replay_url,"replay-manifest.json",4*1024*1024,ref,cached=self.app.catalog.path.parent/"replay-manifest.json")
            if replay.get("format")!="nnnotes.replay-manifest/1":raise ValueError("谱面格式不支持")
            data,_,_=get(url(replay_url,replay["deckData"]["url"]),"deck-data.json",20*1024*1024,replay["deckData"],cached=self.app.catalog.path)
            p=data["provenance"];inputs=build["inputs"]
            if p.get('catalog',{}).get('resourceVersion') not in (None,resource):raise ValueError('公开资源版本跨来源不一致')
            if inputs["masterRegion"]!="hk-tw-mo" or inputs["masterVersion"]!=p["master"]["version"] or inputs["clientVersion"]!=p["client"]["versionName"]:
                raise ValueError("Moenotes 区服、Master 或客户端不一致")
            charts={c["scoreId"]:c for c in data["charts"]}
            if len(charts)!=len(replay["charts"]) or set(charts)!={c["scoreId"] for c in replay["charts"]}:raise ValueError("谱面清单不一致")
            for c in replay["charts"]:
                if charts[c["scoreId"]]["asset"]["sha256"]!=c["assetSha256"]:raise ValueError("谱面资源摘要不一致")
            identity_doc,h,elapsed=get(IDENTITY,"identity.json")
            if identity_doc.get("schema")!="haneoka-resource-release-identity-v1" or identity_doc.get("server")!="intl":raise ValueError("Haneoka 区服身份不匹配")
            identity={k:identity_doc[k] for k in ("server","releaseId","sourceId")}
            release=identity["releaseId"]
            if not isinstance(release,str) or not release.startswith("r-") or not release[2:].isalnum():raise ValueError("公开发布 ID 无效")
            # Only this fresh unpinned identity response is used as a clock source.
            try:self.clock.observe(h,IDENTITY,elapsed)
            except (ValueError,TypeError,OverflowError):pass
            try:client,ch,ct=get(CLIENT,"game-client-manifest.json")
            except urllib.error.HTTPError as refusal:
                if refusal.code!=403:raise
                error_doc=json.loads(refusal.read(4096))
                if error_doc.get('error',{}).get('code')!='content_unpublished':raise
                # Switch to a separately validated, explicitly public source contract.
                # No retry or altered request to the refused endpoint.
                self.public_git_candidate(stage);return
            try:self.clock.observe(ch,CLIENT,ct)
            except (ValueError,TypeError,OverflowError):pass
            if client.get('server')!='intl':raise ValueError('资料区服不匹配，未启用')
            if client.get('sourceId')!=identity['sourceId']:
                # A bounded pointer refresh only; no authentication or resource bypass.
                identity_doc,h,_=get(IDENTITY+'&refresh='+uuid.uuid4().hex,'identity.json')
                if identity_doc.get('schema')!='haneoka-resource-release-identity-v1' or identity_doc.get('server')!='intl':raise ValueError('发布身份无效')
                identity={k:identity_doc[k] for k in ('server','releaseId','sourceId')};release=identity['releaseId']
                if not re.fullmatch('r-[a-f0-9]{20}',release) or client.get('sourceId')!=identity['sourceId']:raise SourcesPending('公开资料正在切换版本')
            if client['master']['systemVersion']!=inputs['masterVersion']:
                self.public_candidate(stage,client,identity);return
            same=self.app.catalog.identity==identity
            expected={"sha256":self.app.catalog.manifest["metadataSha256"]} if same and self.app.catalog.manifest else None
            meta,mh,_=get("https://haneoka.org/api/v1/team-builder/intl?release="+release,"metadata.json",12*1024*1024,
                expected,cached=self.app.catalog.path.parent/"metadata.json" if expected else None)
            for headers in [mh,ch]:
                if headers.get("X-Local-Verified-Cache")=="1":continue # pinned identity + previously verified local SHA
                lower={k.lower():v for k,v in headers.items()}
                if lower.get("x-haneoka-release-id")!=release or lower.get("x-haneoka-source-id")!=identity["sourceId"]:
                    raise SourcesPending("公开来源正在切换版本")
            if meta["identity"]!=identity or client.get("server")!="intl" or client.get("sourceId")!=identity["sourceId"] or client["master"]["systemVersion"]!=inputs["masterVersion"]:
                raise SourcesPending("公开资料版本或发布身份尚未同步")
            table_shas={t["file"].removesuffix(".bin"):t["sha256"] for t in client["master"]["tables"]}
            source_tables=p["master"]["tables"]
            missing=set(data['master'])-set(source_tables)
            optional=OPTIONAL_EMPTY_TABLES
            if (any(n not in optional or n in table_shas or data['master'][n]!={'columns':[],'rows':[]} for n in missing)
                    or any(table_shas.get(n)!=v["sha256"] for n,v in source_tables.items())):
                raise SourcesPending("公开资料的原始表尚未同步")
            manifest={"format":"ournotes-local.dataset-bundle/1","dataSha256":sha((stage/"deck-data.json").read_bytes()),
                "metadataSha256":sha((stage/"metadata.json").read_bytes()),"identity":identity,
                "masterVersion":inputs["masterVersion"],"resourceVersion":inputs["resourceVersion"],
                "modelSha256":MODEL_SHA,"baselineSha256":DATA_SHA,"receipts":receipts,
                "policy":"reviewed-rules-and-content/2","accountUsed":False,"privateKeysUsed":False}
            self.activate(stage,manifest)
        except Exception as e:
            # No partial pointer activation, credentials, retry loop or remote executable download.
            unpublished=False
            if isinstance(e,urllib.error.HTTPError) and e.code==403:
                try:
                    error_doc=json.loads(e.read(4096))
                    unpublished=isinstance(error_doc,dict) and isinstance(error_doc.get('error'),dict) and error_doc['error'].get('code')=='content_unpublished'
                except (ValueError,OSError):pass
            if (isinstance(e,urllib.error.HTTPError) and urllib.parse.urlsplit(e.url).hostname=='api.github.com'
                    and (e.code==429 or e.code==403 and ('rate limit' in str(e.reason).lower()
                        or (e.headers or {}).get('X-RateLimit-Remaining')=='0' or (e.headers or {}).get('Retry-After')))):
                now=time.time()
                retry=(e.headers or {}).get('Retry-After','')
                reset=(e.headers or {}).get('X-RateLimit-Reset','')
                delay=max(60,int(retry) if re.fullmatch(r'[0-9]{1,8}',retry) else 0,
                          int(reset)-int(now)+5 if re.fullmatch(r'[0-9]{10}',reset) else 0)
                if delay==60 and not retry and not reset:delay=1800
                when=time.strftime('%H:%M',time.localtime(now+delay))
                self.set('retained',f'GitHub 资料接口暂时限流，预计 {when} 自动重试。可继续使用本机资料配队。',
                         updateKind='rate-limited',details=f'GitHub HTTP {e.code}，无需重新登录。',
                         retryAfterSeconds=delay,revision=self.state()['revision']+1)
            elif unpublished:
                self.set('retained','资料站尚未公开更新必需的文件；本次未更新，可继续使用已保存的内容配队。',
                    updateKind='content-unpublished',details='Haneoka 公开资料访问被拒绝（HTTP 403，content_unpublished）。未尝试绕过限制，未启用未经校验的新资料。',
                    retryAfterSeconds=1800,revision=self.state()['revision']+1)
            elif isinstance(e,SourcesPending):
                self.pending_checks+=1;delay=(300,600,1800)[min(self.pending_checks-1,2)]
                self.set('retained','公开资料源尚未同步，助手会自动重试；当前保留已保存资料。',
                    updateKind='sources-pending',details=str(e),retryAfterSeconds=delay,revision=self.state()['revision']+1)
            else:
                if any(s in str(e) for s in ('规则表变化','客户端版本变化','计算模型已变化','未审核','表结构变化','计算表集合变化','导出格式不兼容')):
                    kind,message='app-update-required','发现尚未支持的新计算规则，需要更新助手'
                elif isinstance(e,(urllib.error.URLError,TimeoutError,ConnectionError)):
                    kind,message='check-failed','网络或公开资料服务暂不可用，将自动重试'
                elif isinstance(e,(ValueError,KeyError,TypeError)):
                    kind,message='integrity-failed','资料不完整或校验失败，未启用本次下载'
                else:
                    kind,message='check-failed','本次资料检查未完成，将自动重试'
                self.set('retained',message+'；已保留旧资料。',updateKind=kind,details=str(e)[:240],
                         retryAfterSeconds=1800,revision=self.state()['revision']+1)
            if self.clock.now() is None and not self.stop.is_set() and not (self.clock_thread and self.clock_thread.is_alive()):
                # Read the existing public build endpoint only as an independent HTTPS
                # clock. Its (possibly older) game data is NEVER activated here.
                try:
                    # A unique clock query avoids reusing an aged CDN Date. This is
                    # the already-public build endpoint, never the refused file.
                    clock_url=BUILD+'?clock='+uuid.uuid4().hex
                    clock_doc,headers,elapsed=get(clock_url,'clock-build.json')
                    if clock_doc.get('format')=='moenotes.music-data-build/1':self.clock.observe(headers,clock_url,elapsed)
                except (OSError,ValueError,KeyError,TypeError,OverflowError):pass
        finally:
            receipts+=self.public_receipts
            total+=sum(r['bytes'] for r in self.public_receipts if not r.get('cacheHit'))
            if self.state()['phase'] in ('updated','current','prepared'):self.pending_checks=0
            self.next_check=time.monotonic()+self.state().get('retryAfterSeconds',1800) if self.state()['phase']=='retained' else time.monotonic()+1800
            write_json(self.store.root/"last-check.json",{"status":self.state(),"receipts":receipts,"bytes":total,
                "elapsedMs":(time.monotonic()-started)*1000,"clock":self.clock.state(),
                "checkedMonotonic":time.monotonic(),"bootTime":psutil.boot_time(),
                "datasetId":self.app.catalog.data_sha,"identity":self.app.catalog.identity})
            if stage.exists():
                for file in stage.iterdir():
                    if file.is_file():file.unlink()
                stage.rmdir()
