"""Desktop-only first-run bootstrap and explicit, non-destructive P3 migration.

No game data, account fixture, SDK or credentials are part of the frozen program.
The pinned calculation baseline can start without historical display metadata.
All subsequent updates use the unchanged conservative P3 updater.
"""
from __future__ import annotations
import gc
import hashlib
import json
import os
from pathlib import Path
import secrets
import re
import shutil
import sys
import threading
from types import SimpleNamespace
import urllib.request
import uuid
from adapters.otonote import InputError
from local_app.data import Catalog, DATA_SHA, P1, display_metadata
from local_app.resource import ComputeLease
from local_app.server import Application, Handler, LocalHTTPServer, atomic
from local_app.updates import IDENTITY, download, NoRedirect, Store, Updater
from local_app.onboarding import SetupError, read_profile, raw_export_summary, explain, item_questions, apply_items, other_issues
from local_app.reviewed import select_for_import
from local_app.preferences import Preferences

REPLAY="https://storage.bdon.moe/moenotes/music-data/replay/33315c123b30e86832e7dd4130a76cc82da153f3f01a9b7eb0de5e8e9f3390c6/"
META="https://haneoka.org/api/v1/team-builder/intl?release=r-f112d14267388ae15324"
META_SHA="014f3666eb3ff124687a0b8fbf07e1037d3f47e0f6c48a39fe797cadcc5ede0f"
READING_URL="https://raw.githubusercontent.com/StarMoe-org/moenotes-masterdata/4527835bfb95f9d2db8c12690e53d425ce10d519/hk-tw-mo/MasterText.json"
READING_SHA="1b1e9cae276c2df645dbe703611e70e0f58122d291c40aab67a31d3f53a3f3fb"
OLD_READING_SHA="92a82b3983b80156a760b5bca1c34d105a47d05986306a3d54b4f1fd00fc104a"
BASE_FILES={"public/deck-data.json":(DATA_SHA,8*1024**2),"public/team-builder.json":(META_SHA,12*1024**2)}
BUNDLE_REQUIRED=("deck-data.json","metadata.json","bundle.json")
BUNDLE_OPTIONAL=("music-build.json","replay-manifest.json","identity.json","game-client-manifest.json","public-build.json","public-master-manifest.json")

def fetch_display(stage):
    raw,_,_=download(IDENTITY,1024**2)
    doc=json.loads(raw)
    if not isinstance(doc,dict) or doc.get('schema')!='haneoka-resource-release-identity-v1' or doc.get('server')!='intl':
        raise ValueError('区服身份无效')
    identity={k:doc[k] for k in ('server','releaseId','sourceId')}
    release=identity['releaseId']
    if not re.fullmatch(r'r-[0-9a-f]{20}',release):raise ValueError('发布身份无效')
    raw,headers,_=download(META.split('?')[0]+'?release='+release,12*1024**2)
    headers={k.lower():v for k,v in headers.items()}
    if headers.get('x-haneoka-release-id')!=release or headers.get('x-haneoka-source-id')!=identity['sourceId']:
        raise ValueError('名称资料正在切换版本')
    sha=hashlib.sha256(raw).hexdigest()
    display_metadata(raw,identity,sha)
    (stage/'public/display.json').write_bytes(raw)
    atomic(stage/'public/display-receipt.json',dict(identity=identity,sha256=sha))

def copy_bundle(source,destination):
    # Historical bundles retain their actual receipts, not invented moving-latest documents.
    for name in BUNDLE_REQUIRED:safe_copy(source/name,destination/name)
    for name in BUNDLE_OPTIONAL:
        if (source/name).exists():safe_copy(source/name,destination/name)

def checked(raw,expected,maximum):
    if len(raw)>maximum or hashlib.sha256(raw).hexdigest()!=expected:raise ValueError("初始化资料摘要或大小不匹配，未启用")
    json.loads(raw)
    return raw

def safe_copy(source,destination,maximum=24*1024**2):
    source=Path(source)
    if source.is_symlink() or not source.is_file() or source.stat().st_size>maximum:raise ValueError("迁移文件无效或超过限制")
    destination.parent.mkdir(parents=True,exist_ok=True)
    destination.write_bytes(source.read_bytes())

def remove_stage(stage,parent):
    stage=stage.resolve();parent=parent.resolve()
    if stage.parent!=parent or not stage.name.startswith("staging-"):raise ValueError("拒绝清理非临时目录")
    if stage.exists():shutil.rmtree(stage)

class Desktop:
    def __init__(self,home,worker):
        self.home=Path(home);self.worker=Path(worker);self.app=None;self.server=None
        self.preferences=Preferences(self.home/'preferences.json')
        self.token=secrets.token_urlsafe(32);self.lock=threading.RLock();self.busy=False
        self.message="选择 OtoNote 导出的 JSON 文件，游戏资料会自动准备。"
        self.error=None;self.phase="welcome";self.step=0;self.pending=None;self.notice=None
        self.raw_import=None;self.login_draft=None
        if (self.home/"state/account.json").is_file():
            try:
                if not self.unused_login():self.open()
            except Exception:self.error="已保存的卡库暂时无法读取。请先备份本机数据，再检查旧版备份；为保护养成记录，不会自动覆盖。";self.phase="error"

    def unused_login(self):
        # A zero count alone can also mean an intentionally empty manual library.
        from local_app.manual import blank
        from local_app.cultivation import create
        state=self.home/'state'
        if state.is_symlink() or state.is_junction() or not (state/'account.json').is_file():return False
        report=json.loads((state/'account.json').read_bytes())
        if report.get('counts')!={'members':0,'snaps':0} or report.get('rawImport'):return False
        if report.get('source',{}).get('sourceReleaseId','').endswith('-0000000000000'):
            journal=state/'cultivation.json'
            return (report==blank(Store(state/'datasets').load(),True)
                    and journal.is_file() and json.loads(journal.read_bytes())==create(report))
        return False

    def progress(self,step,message):
        with self.lock:self.step=step;self.phase="preparing";self.message=message

    def open(self):
        def notify_results_ready():
            try:print("OURNOTES_RESULTS_READY",flush=True)
            except OSError:pass  # The native parent can close while a search finishes.
        # Keep existing populated caches, but let new installs retain art across
        # cancelled sign-ins and replacement of a pristine placeholder.
        cached=self.home/'state/images'
        if not any(cached.glob('*.png')):cached=self.home/'images'
        app=Application(self.home/"state",binary=self.worker,worker_args=["--compute"],allow_example=False,image_dir=cached,
                        on_results_ready=notify_results_ready,worker_session=True)
        if app.validation["errors"]:
            app.close();raise ValueError("个人养成存在无效字段，未载入")
        app.token=self.token;app.preferences=self.preferences;self.app=app
        if self.server:
            self.server.app=app
            app.media.preload(app.catalog)

    def state(self):
        with self.lock:
            return {"ready":self.app is not None,"busy":self.busy,"message":self.message,"error":self.error,
                "token":self.token,"home":str(self.home),"baselineReady":(P1/"public/deck-data.json").is_file(),
                "phase":self.phase,"step":self.step,"notice":self.notice,
                'rawImport':None if self.raw_import is None else {k:self.raw_import[k] for k in ('id','counts','existingHome')},
                "pending":None if self.pending is None else {"id":self.pending["id"],"counts":self.pending["report"]["counts"],"groups":self.pending["groups"],"issues":self.pending["issues"]}}

    def start(self,operation,value):
        with self.lock:
            if self.busy:raise InputError("正在处理，请稍候")
            if self.app:raise InputError("卡库已建立；为保护个人修订，不允许再次覆盖迁移。日常更新请使用主页的更新卡库。")
            self.busy=True;self.error=None;self.phase="preparing";self.message="正在检查你选择的文件…"
        def run():
            try:
                if operation=="download":self.baseline()
                elif operation in ("manual","login","archive"):
                    from local_app.manual import blank,restore
                    self.baseline(refresh=operation=="archive")
                    catalog=Store(self.home/"prepared-datasets").load()
                    report=blank(catalog,operation=="login")
                    if operation=="archive":
                        import copy
                        restore(catalog,report,value["text"])
                        for key in ("eligible","player","ownedFacts"):report["facts"][key]=copy.deepcopy(report["snapshot"][key])
                    stage=self.stage_report(report,catalog)
                    try:
                        self.publish(stage)
                        if operation=="login":self.login_draft=self.app.report_path.read_bytes()
                    finally:remove_stage(stage,self.home)
                elif operation=="migrate":self.migrate(value.get("path",""))
                elif operation=="import":self.import_account(value)
                elif operation=="begin":self.welcome_import(value)
                elif operation=='raw-copy':self.copy_for_raw(value)
                elif operation=="complete":self.complete_import(value)
                else:raise InputError("未支持的初始化操作")
            except Exception as error:
                with self.lock:
                    self.error=explain(error,operation);self.message="请按提示检查后重试。";self.phase="error"
            finally:
                with self.lock:self.busy=False
        threading.Thread(target=run,daemon=True).start()
        return self.state()

    def cancel_login(self):
        # Only this process's untouched, pre-login placeholder can be retired.
        with self.lock:
            app=self.app
            if self.busy or not app or self.login_draft is None or not app.gate.acquire(False):
                return False
            try:
                if (app.account_sync.state() or {}).get('status') in ('running','preview','needs-data'):return False
                if app.report_path.read_bytes()!=self.login_draft or any(app.report['counts'].get(k) for k in ('members','snaps')):return False
                app.close()
                try:
                    (self.home/'state').rename(self.home/('staging-'+uuid.uuid4().hex))
                except OSError:
                    self.open()
                    return False
                self.server.app=self.app=None
                self.login_draft=None;self.phase='welcome';self.message='请选择建库方式。'
                return True
            finally:app.gate.release()

    def baseline(self,source=None,*,refresh=True):
        self.progress(1,"正在准备游戏资料，首次使用可能需要片刻…")
        # Every resource is staged and hashed before replacing a damaged/missing baseline.
        # Valid baseline bytes are immutable; no personal data is present here.
        stage=self.home/("staging-"+uuid.uuid4().hex);stage.mkdir()
        receipts=[]
        try:
            for name,(digest,maximum) in BASE_FILES.items():
                old=P1/name
                if old.is_file() and hashlib.sha256(old.read_bytes()).hexdigest()==digest:raw=old.read_bytes();origin="verified-local"
                elif name.endswith('team-builder.json') and not (source and (Path(source)/name).is_file()):
                    if not (P1/'public/display-receipt.json').exists() and source is None:
                        try:fetch_display(stage)
                        except (OSError,ValueError,KeyError,TypeError):
                            self.notice="名称资料暂不可用，部分项目先显示编号。"
                    continue
                elif source is not None:
                    path=Path(source)/name
                    if path.is_symlink():raise ValueError("拒绝迁移符号链接")
                    raw=path.read_bytes();origin=str(path)
                else:
                    origin=REPLAY+"deck-data.json"
                    raw,_,_=download(origin,maximum)
                checked(raw,digest,maximum)
                path=stage/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
                receipts.append({"file":name,"source":origin,"sha256":digest,"bytes":len(raw)})
            reading="master-source/hk-tw-mo/MasterText.json"
            try:
                if source is not None:raw=(Path(source)/reading).read_bytes()
                elif (P1/reading).is_file() and hashlib.sha256((P1/reading).read_bytes()).hexdigest() in {READING_SHA,OLD_READING_SHA}:raw=(P1/reading).read_bytes()
                else:
                    with urllib.request.build_opener(NoRedirect).open(urllib.request.Request(READING_URL,headers={"User-Agent":"OurNotes-Team-Up/0.4"}),timeout=15) as response:raw=response.read(6*1024**2+1)
                if hashlib.sha256(raw).hexdigest() not in {READING_SHA,OLD_READING_SHA}:raise ValueError("读音资料摘要不符")
                if len(raw)>6*1024**2:raise ValueError("读音资料过大")
                path=stage/reading;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
                receipts.append({"file":reading,"source":READING_URL,"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw)})
            except Exception:
                # Do not invent phonetics: title search stays available, absent readings are disclosed.
                self.notice="歌曲读音暂时没有下载成功，部分罗马音搜索可能不可用；中文、日文名称仍可搜索。"
            for path in stage.rglob("*.json"):
                target=P1/path.relative_to(stage);target.parent.mkdir(parents=True,exist_ok=True);os.replace(path,target)
            atomic(P1/"receipts.json",{"format":"ournotes-desktop.baseline/1","resources":receipts})
            Catalog() # full schema, model, region, rules, metadata and time-pair checks
            if len(receipts)==3:self.message="游戏资料已通过检查。"
        finally:remove_stage(stage,self.home)
        if source is None and refresh:
            self.message="正在核对游戏资料版本…"
            store=Store(self.home/"prepared-datasets")
            updater=Updater(SimpleNamespace(catalog=store.load()),store,catalog_only=True)
            updater.run()
            if updater.prepared is not None:
                store.commit(updater.prepared)
                self.message="游戏资料已准备好。"
            else:self.notice="最新游戏资料暂未启用，正在查找适合这份卡库、已经通过检查的资料。"

    def publish(self,stage,*,require_ready=False):
        target=self.home/"state"
        if target.exists() and not self.unused_login():raise InputError("桌面数据目录已存在；拒绝覆盖卡库与修订记录。请保留备份并检查。")
        # Validate the copy with the SAME Rust library as the desktop app, before publishing.
        app=Application(stage,binary=self.worker,worker_args=["--compute"],allow_example=False)
        try:
            if app.validation["errors"]:raise ValueError("迁入的养成未通过计算核心校验")
            if require_ready and not app.validation["ready"]:raise SetupError("还有必要的养成信息未确认，请重新核对后再保存。")
        finally:app.close()
        del app
        gc.collect() # release the closed staging catalog before loading the persistent copy
        backup=None
        if target.exists():
            if not self.unused_login():raise InputError("原卡库已更改，请重新启动")
            backup=self.home/("login-backup-"+uuid.uuid4().hex)
            target.rename(backup)
        try:stage.rename(target)
        except OSError:
            if backup and not target.exists():backup.rename(target)
            raise
        self.open();self.app.updater.start();self.message="导入成功，正在进入配队首页…";self.phase="done"

    def migrate(self,raw_path):
        if not isinstance(raw_path,str) or not raw_path.strip():raise SetupError("请填写以前使用本工具的文件夹位置。")
        legacy={"daily":"org.ournotes.teamup.experimental.import","stable":"org.ournotes.teamup"}
        if raw_path in legacy:
            raw_path=str(Path(os.environ["LOCALAPPDATA"])/legacy[raw_path])
        if (self.home/"state").exists() and not self.unused_login():raise InputError("已有卡库，不能覆盖迁移")
        source=Path(raw_path.strip().strip('"')).expanduser().resolve()
        if source==self.home.resolve() or self.home.resolve().is_relative_to(source/"artifacts/p2/state"):raise InputError("迁移源与桌面目录不能重叠")
        if (source/"state/account.json").is_file():
            state=source/"state";baseline_source=source/"baseline"
        else:
            state=source/"artifacts/p2/state";baseline_source=source/"artifacts/p1"
        if not (state/"account.json").is_file():raise SetupError("这个文件夹里没有找到旧版卡库。请选择以前解压本工具的完整文件夹，而不是单个 JSON 文件。")
        self.baseline(baseline_source)
        stage=self.home/("staging-"+uuid.uuid4().hex);stage.mkdir()
        try:
            for name in ["account.json","cultivation.json"]:
                if (state/name).exists():safe_copy(state/name,stage/name)
            history=state/"cultivation-history"
            if history.is_dir():
                files=list(history.glob("*.json"))
                if len(files)>100:raise ValueError("历史档案超过迁移预算，请先单独备份")
                for file in files:safe_copy(file,stage/"cultivation-history"/file.name)
            for folder,length in [("imports",64),("library-update-history",32)]:
                archive=state/folder
                if not archive.exists():continue
                if archive.is_symlink() or not archive.is_dir():raise InputError("更新备份位置无效")
                files=list(archive.glob("*.json"))
                if len(files)>100 or sum(f.stat().st_size for f in files)>64*1024**2:raise InputError("更新备份超过迁移大小限制，请先单独备份")
                for file in files:
                    if len(file.stem)!=length or any(c not in "0123456789abcdef" for c in file.stem):raise InputError("更新备份名称无效")
                    safe_copy(file,stage/folder/file.name)
            datasets=state/"datasets"
            for pointer in ["active.json","previous.json"]:
                path=datasets/pointer
                if not path.exists():continue
                key=json.loads(path.read_bytes())["bundle"]
                if len(key)!=64 or any(c not in "0123456789abcdef" for c in key):raise ValueError("P3 版本指针无效")
                copy_bundle(datasets/key,stage/"datasets"/key)
                safe_copy(path,stage/"datasets"/pointer)
            atomic(stage/"migration.json",{"format":"ournotes-desktop.migration/1","source":str(state),
                "accountSha256":hashlib.sha256((state/"account.json").read_bytes()).hexdigest(),
                "journalSha256":hashlib.sha256((state/"cultivation.json").read_bytes()).hexdigest() if (state/"cultivation.json").exists() else None,
                "policy":"explicit-copy-no-source-mutation-no-calculation-or-media-cache"})
            prefs=source/"preferences.json"
            target=self.home/"preferences.json"
            settings=None
            if prefs.is_file() and not target.exists():
                settings=Preferences(prefs).read()
                if settings.pop("notice",None):raise InputError("旧版设置损坏，请检查备份")
            self.progress(3,"正在保存卡库和养成修改记录…")
            self.publish(stage)
            if settings is not None and not target.exists():atomic(target,settings)
        finally:remove_stage(stage,self.home)

    def stage_report(self,report,catalog):
        stage=self.home/("staging-"+uuid.uuid4().hex);stage.mkdir()
        try:
            atomic(stage/"account.json",report)
            if catalog.manifest is not None:
                key=catalog.path.parent.name
                copy_bundle(catalog.path.parent,stage/"datasets"/key)
                atomic(stage/"datasets/active.json",{"bundle":key,"datasetId":catalog.data_sha})
            return stage
        except Exception:remove_stage(stage,self.home);raise

    def welcome_import(self,value):
        with self.lock:self.pending=None;self.notice=None;self.raw_import=None
        counts=raw_export_summary(value.get('text'))
        if counts is not None:
            if os.environ.get('OURNOTES_EXPERIMENTAL')!='1':
                raise SetupError('已识别独立导出格式。请使用卡库更新实验版导入；无需重新导出文件。')
            existing=Path(os.environ['LOCALAPPDATA'])/'org.ournotes.teamup' if os.environ.get('LOCALAPPDATA') else None
            if existing is not None and (not (existing/'state/account.json').is_file() or existing.resolve()==self.home.resolve()):existing=None
            with self.lock:
                self.raw_import={'id':uuid.uuid4().hex,'counts':counts,'text':value['text'],
                    'name':value.get('name','ournotes-growth.json'),'existingHome':str(existing.resolve()) if existing else None}
                self.phase='raw-update';self.message='文件已识别。先复制你已有的卡库，再核对这次更新。'
            return
        raw=read_profile(value.get("text")) # reject wrong files before any download
        self.baseline()
        self.progress(2,"正在核对成员卡、留影和实际养成…")
        self.message="卡库文件已识别，正在查找配套游戏资料…"
        catalog,historical=select_for_import(raw,Store(self.home/"prepared-datasets"))
        if historical:self.notice="已找到适合这份卡库的已验证游戏资料，可以继续导入。最新资料仍需审核，目前可能不包含最新活动。"
        report,_=catalog.prepare(raw,False)
        stage=self.stage_report(report,catalog)
        try:
            preview=Application(stage,binary=self.worker,worker_args=["--compute"],allow_example=False)
            try:validation=preview.validation
            finally:preview.close()
            del preview
            gc.collect()
            groups=item_questions(report,catalog);issues=other_issues(validation)
            if not validation["ready"]:
                if validation["errors"] and not issues:issues=["部分养成数据未通过检查，请在 OtoNote 核对后重新导出。"]
                with self.lock:
                    self.pending={"id":uuid.uuid4().hex,"report":report,"catalog":catalog,"groups":groups,"issues":issues}
                    self.phase="facts";self.message="文件中没有记录全部养成信息，请再确认一下。"
                return
            self.progress(3,"正在保存你的卡库…");self.publish(stage,require_ready=True)
        finally:remove_stage(stage,self.home)

    def copy_for_raw(self,value):
        pending=self.raw_import
        if os.environ.get('OURNOTES_EXPERIMENTAL')!='1' or pending is None or pending['id']!=value.get('id') or value.get('confirmCopy') is not True:
            raise SetupError('请确认只复制已有卡库到实验版；尚未应用新文件。')
        if not pending['existingHome']:raise SetupError('没有找到以前保存的桌面卡库。请先从旧版导入数据，或先导入原有 OtoNote 个人养成 JSON。')
        self.migrate(pending['existingHome'])
        try:self.app.welcome_preview=self.app.update_files('preview',{'text':pending['text'],'name':pending['name']})
        except Exception:
            self.app.welcome_preview={'welcomeError':'已有卡库已复制，原文件尚未应用。请在更新卡库入口重新选择这个 JSON，查看具体检查结果。'}
        self.raw_import=None

    def complete_import(self,value):
        pending=self.pending
        if pending is None or value.get("id")!=pending["id"]:raise SetupError("这份确认页面已经过期，请重新选择卡库文件。")
        if pending["issues"]:raise SetupError("请先在 OtoNote 补齐提示的养成信息，再重新导入。")
        report=apply_items(pending["report"],pending["catalog"],value.get("answers"))
        self.progress(3,"正在检查并保存你确认的养成…")
        stage=self.stage_report(report,pending["catalog"])
        try:self.publish(stage,require_ready=True);self.pending=None
        finally:remove_stage(stage,self.home)

    def import_account(self,value):
        if not isinstance(value.get("text"),str):raise InputError("请选择 OtoNote JSON")
        catalog=Store(self.home/"prepared-datasets").load()
        report,unknown=catalog.prepare(value["text"].encode("utf-8"),value.get("confirmUnowned") is True)
        # Missing facts stay missing; never require a blanket ownership confirmation.
        stage=self.home/("staging-"+uuid.uuid4().hex);stage.mkdir()
        try:
            atomic(stage/"account.json",report)
            if catalog.manifest is not None:
                key=catalog.path.parent.name
                copy_bundle(catalog.path.parent,stage/"datasets"/key)
                atomic(stage/"datasets/active.json",{"bundle":key,"datasetId":catalog.data_sha})
            self.publish(stage)
            if unknown:self.message="卡库已导入，但仍有未确认的乐器；请在更新卡库中核对。"
        finally:remove_stage(stage,self.home)

class DesktopHandler(Handler):
    def do_GET(self):
        if not self.safe_host():self.send_json({"error":"拒绝非本机访问"},403);return
        desktop=self.server.desktop
        if self.path=="/favicon.ico":self.send_response(204);self.end_headers();return
        if self.path=="/api/desktop":self.send_json(desktop.state());return
        if self.path=='/api/preferences':self.send_json(desktop.preferences.read());return
        if desktop.app is not None:return super().do_GET()
        if self.path.startswith("/api/"):self.send_json({"error":"请先建立本机卡库"},409);return
        files={"/":"desktop-init.html","/desktop-init.js":"desktop-init.js","/desktop-init.css":"desktop-init.css",'/theme.css':'theme.css'}
        name=files.get(self.path)
        if name is None:self.send_json({"error":"页面不存在"},404);return
        path=Path(os.environ["OURNOTES_WEB"])/name;raw=path.read_bytes()
        self.send_response(200);self.send_header("Content-Type",{"html":"text/html; charset=utf-8","js":"text/javascript; charset=utf-8","css":"text/css; charset=utf-8"}[name.rsplit(".",1)[1]])
        self.send_header("Content-Length",str(len(raw)));self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers();self.wfile.write(raw)

    def do_POST(self):
        is_preferences=self.path=='/api/preferences'
        if is_preferences and self.server.desktop.app is not None:return super().do_POST()
        if not self.path.startswith("/api/desktop/") and not is_preferences:
            if self.server.desktop.app is not None:return super().do_POST()
            self.send_json({"error":"请先建立本机卡库"},409);return
        expected="http://"+self.server.authority;desktop=self.server.desktop
        if not self.safe_host() or self.headers.get("Origin",expected)!=expected or self.headers.get("X-Local-Token")!=desktop.token:
            self.send_json({"error":"本机页面授权已过期"},403);return
        try:
            if self.headers.get("Content-Type","").split(";",1)[0]!="application/json":raise InputError("需要 JSON 输入")
            length=int(self.headers.get("Content-Length","0"))
            if not 0<length<=(8192 if is_preferences else 20*1024**2):raise InputError("请求超过限制")
            self.connection.settimeout(10);value=json.loads(self.rfile.read(length))
            if is_preferences:self.send_json(desktop.preferences.save(value));return
            operation=self.path.removeprefix("/api/desktop/")
            if operation=="cancel-login":
                self.send_json({"cancelled":desktop.cancel_login()});return
            if operation not in {"manual","login","archive","download","migrate","import","begin","complete","raw-copy"}:raise InputError("操作不存在")
            self.send_json(desktop.start(operation,value))
        except (ValueError,InputError,TypeError):self.send_json({"error":"输入无效，或已有数据禁止覆盖"},400)

def serve(home,worker,copy_library_from=None):
    with ComputeLease():
        desktop=Desktop(home,worker)
        if copy_library_from is not None and not (home/"state").exists():
            desktop.migrate(str(copy_library_from))
        server=LocalHTTPServer(("127.0.0.1",0),DesktopHandler);server.daemon_threads=True
        server.authority=f"127.0.0.1:{server.server_port}";server.app=desktop.app;server.desktop=desktop;desktop.server=server
        print("OURNOTES_READY:http://"+server.authority,flush=True)
        def parent_input():
            try:sys.stdin.readline()
            finally:
                if desktop.app:desktop.app.close()
                server.shutdown()
        threading.Thread(target=parent_input,daemon=True).start()
        if desktop.app:
            desktop.app.media.preload(desktop.app.catalog)
            desktop.app.updater.start()
        try:server.serve_forever(poll_interval=.1)
        finally:
            if desktop.app:desktop.app.close()
            server.server_close()
