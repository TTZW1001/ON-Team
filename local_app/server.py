"""Loopback HTTP + bounded native worker and public, data-only updates. No login."""
from __future__ import annotations
import argparse
import copy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import secrets
import subprocess
import threading
import time
import uuid
import webbrowser
import psutil
from adapters.otonote import InputError
from local_app.cultivation import Journal
from local_app.compute_worker import ComputeWorker
from local_app.data import Catalog, DATA, DATA_SHA, MODEL_SHA, P1, ROOT
from local_app.resource import ComputeLease, WorkerJob
from local_app.updates import Store, Updater
from local_app.media import MediaCache, KEY
from local_app.library_updates import LibraryUpdates,fingerprint
from local_app.export_watch import ExportWatch
from local_app.preferences import Preferences
from local_app.account_sync import AccountSync

OTONOTE="https://ournotes.stonebg.cn/"

class BusyError(Exception):pass

class LocalHTTPServer(ThreadingHTTPServer):
    # Windows loopback can reset a burst of thumbnail connections with the
    # standard five-connection accept backlog, even while handlers are idle.
    request_queue_size=32

def atomic(path,value):
    temporary=path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value,ensure_ascii=False),encoding="utf-8")
    temporary.replace(path)

class Application:
    def __init__(self,state_dir=None,*,binary=None,worker_args=(),allow_example=True,on_results_ready=None,worker_session=False,image_dir=None):
        self.directory=Path(state_dir or ROOT/"build/test/state").resolve()
        self.directory.mkdir(parents=True,exist_ok=True)
        self.preferences=Preferences(self.directory/'preferences.json')
        self.store=Store(self.directory/"datasets")
        self.catalog=self.store.load()
        (self.directory/"cache").mkdir(exist_ok=True)
        self.binary=Path(binary) if binary else ROOT/"target/release/ON-Team.exe"
        self.worker_args=list(worker_args) if binary else ["--compute"]
        self.binary_sha=None
        if not self.binary.is_file():raise RuntimeError("请先运行 python build.py 构建后台")
        self.token=secrets.token_urlsafe(32)
        self.gate=threading.Lock();self.lock=threading.RLock()
        self.job=None;self.process=None;self.closing=False
        self.compute_worker=ComputeWorker(self.binary,self.worker_args,self.directory) if worker_session else None
        self.on_results_ready=on_results_ready
        self.report_path=self.directory/"account.json"
        if not self.report_path.exists():
            if not allow_example:raise RuntimeError("请先导入个人卡库；桌面版不包含任何人的示例卡库")
            # Import the already reviewed P1 facts, including that user's exact-source manual confirmation.
            atomic(self.report_path,json.loads((P1/"local/personal-growth.bound.json").read_bytes()))
        self.report=json.loads(self.report_path.read_bytes())
        self.journal=Journal(self.directory/"cultivation.json",self.report)
        self.report=copy.deepcopy(self.journal.data["currentReport"])
        repaired=self.journal.reconcile_imported_items(self.report)
        if repaired:self.report=repaired[0]
        if self.report["snapshot"]["datasetId"]!=self.catalog.data_sha:
            self.report=self.catalog.rebind(self.report)
        try:
            self.validation=self.validate(self.report)
        except Exception:
            if self.compute_worker:self.compute_worker.close()
            raise
        self.catalog.accept_native_options(self.validation)
        if repaired:
            if not self.validation['ready']:raise RuntimeError('乐器导入记录修复未通过计算校验，原卡库未改变')
            journal=repaired[1];journal['currentReport']=self.report
            self.journal.backup_repair(self.report_path)
            self.journal.commit(journal,self.report_path);self.invalidate()
        self.updater=Updater(self,self.store)
        self.media=MediaCache(image_dir or self.directory/"images")
        self.library_updates=LibraryUpdates(self);self.export_watch=ExportWatch(self.update_watched)
        self.account_sync=AccountSync(self)
        self.experimental=os.environ.get('OURNOTES_EXPERIMENTAL')=='1'
        self.sync=None
        if self.experimental:
            from p5.controller import Controller
            self.sync=Controller(self)

    def execute(self,report,request,on_message,*,cancel=None,wall=15,catalog=None,decided=None):
        catalog=catalog or self.catalog
        def interrupt():
            if (cancel and cancel.is_set()) or self.closing:return "cancelled"
            if decided is not None and decided.is_set():return "boundReached"
            if request.get('mode')=='arena':
                now=self.updater.clock.now()
                rule=request['arenaContext']['rule']
                if now is None or not rule['startAt']<=now<rule['endAt']:return "sceneExpired"
            return None
        if self.compute_worker:
            command={'data':str(catalog.path),'baseline':str(DATA),
                     'snapshot':report['snapshot'],'request':request}
            return self.compute_worker.execute(command,on_message,interrupt,wall)
        run_id=uuid.uuid4().hex
        report_file=self.directory/(run_id+".account.json")
        request_file=self.directory/(run_id+".request.json")
        error_file=self.directory/(run_id+".stderr.log")
        paths=(catalog.path,report_file,request_file,DATA)
        atomic(report_file,report);atomic(request_file,request)
        reason=None;peak=0
        flags=(subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS) if os.name=="nt" else 0
        start=time.monotonic();stop=threading.Event()
        proc=None;worker_job=None
        try:
            with error_file.open("wb") as err:
                proc=psutil.Popen([str(self.binary),*self.worker_args,*map(str,paths)],stdout=subprocess.PIPE,
                    stderr=err,creationflags=flags,text=True,encoding="utf-8",cwd=self.directory)
                worker_job=WorkerJob(proc.pid)
                # One low-priority logical core. All high-load work is behind gate, including validation.
                if hasattr(proc,"cpu_affinity"):proc.cpu_affinity(psutil.Process().cpu_affinity()[:1])
                with self.lock:self.process=proc
                def monitor():
                    nonlocal reason,peak
                    while not stop.wait(0.025):
                        try:
                            rss=proc.memory_info().rss;peak=max(peak,rss)
                            reason=interrupt()
                            if reason is None and wall is not None and time.monotonic()-start>wall:reason="wallLimit"
                            if reason is None and rss>768*1024**2:reason="memoryLimit"
                            if reason:
                                proc.kill();return
                        except psutil.NoSuchProcess:return
                monitor_thread=threading.Thread(target=monitor,daemon=True);monitor_thread.start()
                assert proc.stdout is not None
                for line in proc.stdout:
                    if len(line)>2*1024*1024:raise RuntimeError("后台消息超出限制")
                    on_message(json.loads(line))
                proc.wait(timeout=3)
                stop.set();monitor_thread.join(timeout=1)
                if reason:return {"reason":reason,"elapsedMs":(time.monotonic()-start)*1000,"peakRssMiB":peak/1024**2}
                if proc.returncode!=0:raise RuntimeError("计算核心拒绝了当前输入，请查看卡库问题或更换受支持场景")
                return {"reason":"exited","elapsedMs":(time.monotonic()-start)*1000,"peakRssMiB":peak/1024**2}
        finally:
            stop.set()
            if proc is not None:
                if proc.poll() is None:
                    try:proc.kill()
                    except psutil.NoSuchProcess:pass
                proc.wait(timeout=3)
                if proc.stdout:proc.stdout.close()
            if worker_job is not None:worker_job.close()
            with self.lock:
                if self.process is proc:self.process=None
            # Individual known run files only; no recursive removal or arbitrary user path.
            for path in [report_file,request_file,error_file]:path.unlink(missing_ok=True)

    def validate(self,report,*,catalog=None,cancel=None):
        messages=[]
        metrics=self.execute(report,{"operation":"validate"},messages.append,wall=10,catalog=catalog,cancel=cancel)
        if metrics["reason"]!="exited":raise RuntimeError("卡库校验超时")
        return next((m for m in messages if m.get("type")=="validation"),{"ready":False,"missing":[],"errors":[]})

    def account(self):
        s=self.report["snapshot"]
        return {"counts":self.report["counts"],"revision":s["revision"],
                "sourceRelease":self.report["source"]["sourceReleaseId"],"validation":self.validation,
                "pendingGrowth":len(self.report.get("rawImport",{}).get("skipped",[])),
                "growth":s["eligible"],"vipRank":s["player"]["vipRank"],"cultivation":self.journal.info(),
                "snapSkills":{str(r["id"]):self.catalog.edit_rules("snaps",r["id"])["derivedSkills"].get(r["rank"],{})
                    for r in s["eligible"]["snaps"] if str(r['id']) in self.catalog.cards['snaps']},
                "canUndoFileUpdate":bool(self.journal.data.get("fileUpdateUndo")),
                "fileUpdateUndoable":bool(self.journal.data.get("fileUpdateUndo")) and fingerprint(self.report)==self.journal.data["fileUpdateUndo"]["appliedFingerprint"],
                "notices":["按导入的实际养成计算；卡库完整性尚未由账号同步认证。",
                           *( ["原始导出按本机已校验资料自动换算；来源仍未被游戏内对账认证，缺少的信息保留旧值。" if self.report['rawImport'].get('mode')=='automatic-local-projection' else "这份卡库含你逐项核对的原始导出养成；导出版本未自动认证，未核对项目保留旧值。"] if self.report.get("rawImport") else []),
                           "回忆进度未知；仅因当前已审核版本的五张效果表为空而不影响本次模型。",
                            "单人自由演出或挑战演出 · 按填写的 Perfect 率和 Miss 数模拟，其余判定为 Great · 120 种技能顺序等权平均。",
                           "按所选活动中段复算 PT；活动状态由公开资料站校时识别，非游戏服务器授时。"]}

    def state(self):
        with self.lock:
            job={k:copy.deepcopy(v) for k,v in (self.job or {}).items() if not k.startswith("_")}
            if self.job and self.job["status"]=="running":job["elapsedMs"]=(time.monotonic()-self.job["_started"])*1000
            return {"token":self.token,"account":self.account(),"job":job or None,"busy":self.gate.locked(),
                    "datasetId":self.catalog.data_sha,"updates":self.updater.state(),"clock":self.updater.clock.state(),"imageGeneration":self.media.generation,
                    "exportWatch":self.export_watch.state(),'experimental':self.experimental,'sync':self.sync.state() if self.sync else None,
                    'welcomePreviewAvailable':bool(getattr(self,'welcome_preview',None)),'accountSync':self.account_sync.state()}

    def update_files(self,operation,value):
        if not isinstance(value,dict):raise InputError("更新内容无效")
        if operation=="open-otonote":
            # Constant public URL only. No cookies, credentials, headers or user-controlled URL.
            if os.name=="nt":os.startfile(OTONOTE)
            elif not webbrowser.open(OTONOTE):raise InputError("无法打开默认浏览器，请手动打开 OtoNote 网站")
            return {"message":"已请求系统默认浏览器打开 OtoNote。请自行登录并导出个人养成 JSON，再回到这里选择文件。"}
        if operation=="watch":return self.export_watch.configure(value)
        if not self.gate.acquire(blocking=False):raise BusyError("请先等待或取消当前计算，再核对卡库更新")
        try:
            with self.lock:
                if operation=='welcome-preview':
                    result=getattr(self,'welcome_preview',None);self.welcome_preview=None;return result
                if operation=='welcome-update':
                    pending=self.library_updates.pending;initial=getattr(self,'welcome_preview',None);self.welcome_preview=None
                    if initial and initial.get('welcomeError'):raise InputError(initial['welcomeError'])
                    if pending and initial and pending.get('raw') is not None:return self.library_updates.update({'name':pending['name'],'text':pending['raw'].decode('utf-8-sig')})
                    return None
                if operation=='apply':return self.library_updates.update(value)
                if operation=='watch-apply':
                    identity=value.get('id')
                    result=self.library_updates.update(self.export_watch.selected(identity),cancel=lambda:not self.export_watch.is_candidate(identity))
                    self.export_watch.acknowledge(self.report['source']['sha256'])
                    return result
                if operation=="preview":return self.library_updates.preview(value)
                if operation=='review-raw':return self.library_updates.review_raw(value)
                if operation=="watch-preview":return self.library_updates.preview(self.export_watch.selected(value.get("id")))
                if operation=="confirm":
                    result=self.library_updates.commit(value)
                    self.export_watch.acknowledge(self.report["source"]["sha256"])
                    return result
                if operation=="undo":return self.library_updates.undo(value)
                if operation=="discard":self.library_updates.pending=None;return {"discarded":True}
                raise InputError("不支持的卡库更新操作")
        except (OSError,RuntimeError):
            raise InputError("本机检查或保存未完成，当前卡库已保留。请检查磁盘空间及文件夹权限，再重新预览。") from None
        finally:self.gate.release()

    def update_watched(self,identity):
        if self.closing:return False
        try:
            result=self.update_files('watch-apply',{'id':identity})
            self.export_watch.notice(identity,result['message']);return True
        except BusyError:return False
        except Exception as error:
            self.export_watch.notice(identity,'本次导出未应用：'+str(error)[:180]+'；已保留原卡库。');return True

    def library(self):
        with self.lock:
            player=self.report['snapshot']['player']
            original=self.journal.data['originalAccountGrowth']
            ranks={r['id']:r['value'] for r in player['characterRanks']['values']}
            original_ranks={r['id']:r['value'] for r in original['characterRanks']['values']}
            total=player['characterTotalRank']
            if player['characterRanks']['coverage']=='complete':
                total=sum(ranks.values())
            tables=self.catalog.tables
            character_bands={row['_id']:row['_bandID'] for row in tables['MasterCharacter']}
            instrument_bands={row['_id']:row['_bandId'] for row in tables['MasterBandItem']}
            # Presentation data for the same bonus types the Rust engine reads.
            # 7 is ournotes-sim's VIP_DECK_TOTAL_POWER, expressed in basis points.
            tgw_power={}
            for row in tables['MasterVipRankBonus']:
                if row['_vipBonusType']==7:
                    tgw_power.setdefault(row['_vipRank'],row['_value'])
            # Same stat identifiers as BandItemMaps in ournotes-sim. Unknown
            # presentation effects are omitted.
            item_stats={1000:'各项属性',1001:'技巧',1002:'视觉',1003:'表演'}
            item_bonuses={}
            for row in tables['MasterBandItemSkillEffect']:
                stat=item_stats.get(row['_skillEffectType'])
                item_bonuses.setdefault(row['_bandItemId'],{}).setdefault(row['_level'],
                    {'stat':stat,'basisPoints':row['_effectValue']} if stat else None)
            pools=self.validation.get('cardPools',{})
            cards={}
            for kind in ('members','snaps'):
                originals={r['id']:r for r in self.journal.data['originalEligible'][kind]}
                blocked={r['id']:r['reason'] for r in pools.get('live',{}).get(kind,{}).get('excluded',[])}
                arena={r['id']:r['reason'] for r in pools.get('arena',{}).get(kind,{}).get('excluded',[])}
                cards[kind]=[]
                for growth in self.report['snapshot']['eligible'][kind]:
                    identity=growth['id']
                    card=self.catalog.cards[kind].get(str(identity))
                    reason=blocked.get(identity) or (f'激奏暂不可用 · {arena[identity]}' if identity in arena else None)
                    rules=self.catalog.edit_rules(kind,identity) if card else None
                    cards[kind].append({'growth':growth,'original':originals.get(identity,growth),
                        'card':card or {'id':identity,'name':f'卡牌 #{identity}','character':'','thumbnail':None,'rarity':None},
                        'rules':rules,'excluded':reason})
            return {"revision":self.report["snapshot"]["revision"],"cultivation":self.journal.info(),
                'bands':self.catalog.bands,
                'accountGrowth':{'characters':[{'id':i,'name':self.catalog.character_name(i),'value':ranks.get(i),
                    'original':original_ranks.get(i),'bandId':character_bands.get(i)} for i in sorted(self.catalog.playable)],
                    'rankOptions':self.catalog.character_rank_values(),'totalRank':total,
                    'derivedTotal':player['characterRanks']['coverage']=='complete',
                    'rankBonuses':sorted(((r['_rank'],r['_bonus']) for r in tables['MasterCharacterRank']),key=lambda r:r[0]),
                    'totalBonuses':sorted(((r['_totalRank'],r['_bonus']) for r in tables['MasterCharacterTotalRank']),key=lambda r:r[0]),
                    'tgw':{'value':player['vipRank'],'original':original['vipRank'],'levels':self.catalog.tgw_levels(),'powerBonusBp':tgw_power}},
                'instruments':[{'id':i,'name':self.catalog.items.get(i,str(i)),
                    'bandId':instrument_bands.get(i),
                    'bonuses':item_bonuses.get(i,{}),
                    'growth':next((r for r in self.report['snapshot']['player']['bandItemFacts']['values'] if r['id']==i),{'id':i,'owned':None,'level':None}),
                    'original':next((r for r in self.journal.data['originalItems']['values'] if r['id']==i),{'id':i,'owned':None,'level':None}),
                    'levels':self.catalog.instrument_levels(i)} for i in sorted(self.catalog.item_ids)],
                "cards":cards}

    def invalidate(self):
        self.job=None
        for p in (self.directory/"cache").glob("*.json"):
            try:p.unlink()
            except OSError:pass # revision is also included in every cache key

    def catalog_view(self):
        with self.lock:
            c=self.catalog;clock=self.updater.clock
            events=[dict(e,status=clock.classify(e["startMs"],e["endMs"])) for e in c.events]
            current=[e["id"] for e in events if e["status"]=="current" and e["supported"]]
            return {"songs":c.songs,"bands":c.bands,"boosts":c.boosts,"challengeOptions":c.challenge_options,"events":events,"cards":c.cards,"sources":c.sources,
                    "defaultEventId":current[0] if len(current)==1 else None,"clock":clock.state(),"arena":__import__('local_app.arena',fromlist=['view']).view(c,clock)}

    def import_account(self,raw,confirmed):
        if not self.gate.acquire(blocking=False):raise BusyError("正在计算或更新卡库，请先取消当前任务")
        try:
            report,unknown=self.catalog.prepare(raw,confirmed)
            validation=self.validate(report)
            with self.lock:
                self.journal.reset(report,self.report_path);self.report=report;self.validation=validation;self.invalidate()
            return {"account":self.account(),"unknownItems":unknown}
        finally:self.gate.release()

    def revise(self,patch):
        if not self.gate.acquire(blocking=False):raise BusyError("请先取消后台任务再更新养成")
        try:
            report,journal=self.journal.stage(self.report,patch,self.catalog)
            if patch.get("operation","edit")=="edit":self.catalog.validate_edits(report,patch["changes"])
            self.catalog.refresh_coverage(report['snapshot']['player'])
            validation=self.validate(report)
            if validation["errors"]:raise InputError("手动修订未通过真实 Master 校验，未保存")
            with self.lock:
                self.journal.commit(journal,self.report_path);self.report=report;self.validation=validation;self.invalidate()
            return {"account":self.account()}
        finally:self.gate.release()

    def start(self,params):
        if not self.gate.acquire(blocking=False):raise BusyError("已有后台任务，请等待或取消；不会并行搜索")
        try:
            params=self.catalog.normalize(params,self.updater.clock)
            if not self.validation["ready"]:raise InputError("卡库仍有缺项或无效养成，请先更新卡库")
            if hashlib.sha256(self.catalog.path.read_bytes()).hexdigest()!=self.catalog.data_sha:raise InputError("数据文件已改变，请恢复审核版本后重启")
            report=copy.deepcopy(self.report)
            cached_params=copy.deepcopy(params)
            if params.get('mode')=='arena':
                for scene in (cached_params,*cached_params.get('candidateSongs',[])):
                    scene['arenaContext'].pop('checkedAtMs',None)
            if self.binary_sha is None:self.binary_sha=hashlib.sha256(self.binary.read_bytes()).hexdigest()
            identity={"adapter":"p3-v1","data":self.catalog.data_sha,"model":MODEL_SHA,
                "worker":self.binary_sha,"report":report["snapshot"],"request":cached_params,
                "metadata":self.catalog.metadata_sha,
                "scene":"live-song-comparison-v9-rank"}
            key=hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
            job={"id":uuid.uuid4().hex,"status":"running","phase":"loading","params":params,"cacheHit":False,
                 "search":None,"result":None,"notices":[],"_started":time.monotonic(),"_cancel":threading.Event()}
            pool=self.validation.get('cardPools',{}).get('arena' if params.get('mode')=='arena' else 'live')
            if pool is not None:job['cardPool']=pool
            cache=self.directory/"cache"/(key+".json")
            if cache.exists():
                try:
                    entry=json.loads(cache.read_bytes());result=entry["result"]
                    check=hashlib.sha256(json.dumps(result,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
                    if entry["key"]!=key or entry["sha256"]!=check:raise ValueError("cache mismatch")
                    job.update(status="completed",phase="done",cacheHit=True,result=result,search=result["search"],elapsedMs=0)
                    with self.lock:self.job=job
                    self.notify_results_ready(job)
                    self.gate.release();return self.state()["job"]
                except (ValueError,KeyError,TypeError):cache.unlink(missing_ok=True)
            with self.lock:self.job=job
            threading.Thread(target=self.work,args=(job,report,params,key,cache),daemon=True).start()
            return self.state()["job"]
        except Exception:
            self.gate.release();raise

    def work(self,job,report,params,key,cache):
        error=None
        def message(m):
            nonlocal error
            if m['type']=='result' and params.get('arenaAutoCompare') and not params.get('compareSongs'):
                from local_app.arena_comparison import finish
                m=finish(m,params['resultLimit'])
            if m['type']=='progress' and 'comparisonResult' in m:
                from local_app.arena_comparison import finish
                m['teams']=finish(m.pop('comparisonResult'),params['resultLimit'])['teams']
            with self.lock:
                if m["type"]=="error":error=m["message"]
                elif m["type"]=="notice":job["notices"].append(m["message"])
                elif m["type"]=="progress":
                    job["phase"]=m["phase"];job["search"]=m.get("search")
                    if "teams" in m:job["partialTeams"]=m["teams"]
                    if 'arenaProgress' in m:job['arenaProgress']=m['arenaProgress']
                elif m["type"]=="result":job["result"]=m;job["search"]=m["search"]
        try:
            if params.get('compareSongs'):
                from local_app.song_comparison import run
                metrics=run(self,job,report,params,message)
            else:metrics=self.execute(report,params,message,cancel=job["_cancel"],wall=None if params["budgetMs"]==0 else params["budgetMs"]/1000+30)
            with self.lock:
                job["metrics"]=metrics
                if metrics["reason"]=="cancelled":job["status"]="cancelled";job["phase"]="cancelled";job["result"]=None
                elif metrics["reason"]=="memoryLimit":job["status"]="failed";job["error"]="计算进程接近内存上限，任务已停止。请尝试减少结果数量或缩短计算时间。"
                elif metrics["reason"]!="exited":job["status"]="failed";job["error"]="舞台已轮换或校时已过期，请重新检查资料后配队" if metrics['reason']=='sceneExpired' else "已达到外层时间或内存限制，任务已停止"
                elif job["result"] is None:job["status"]="failed";job["error"]=error or "后台未返回完整结果"
                else:
                    job["status"]="completed";job["phase"]="done"
                    result=job["result"]
                    if result['search']['exitReason']!='stoppedWithResults':
                        checksum=hashlib.sha256(json.dumps(result,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
                        atomic(cache,{"key":key,"sha256":checksum,"result":result})
                        # At most 24 private results; a time-limited search remains marked unproven when loaded.
                        for old in sorted(cache.parent.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)[24:]:old.unlink()
        except InputError as e:
            with self.lock:job['status']='failed';job['error']=str(e)
        except Exception:
            with self.lock:job["status"]="failed";job["error"]=error or "计算任务意外中断，请重试。"
        finally:
            with self.lock:
                job["elapsedMs"]=(time.monotonic()-job["_started"])*1000
            try:self.notify_results_ready(job)
            finally:self.gate.release()

    def notify_results_ready(self,job):
        if (self.on_results_ready is not None and not self.closing
                and job["status"]=="completed" and job["result"]["teams"]):
            self.on_results_ready()

    def cancel(self,job_id,keep_results=False):
        with self.lock:
            if self.job and self.job["id"]==job_id and self.job["status"]=="running":
                self.job['_keepResults']=keep_results is True and self.job['params'].get('compareSongs') is True
                self.job["_cancel"].set()
        return {"accepted":True}

    def close(self):
        self.closing=True
        if self.compute_worker:self.compute_worker.close()
        self.account_sync.close()
        if self.sync:self.sync.close()
        self.updater.stop.set()
        self.export_watch.close()
        self.media.close()
        with self.lock:
            if self.process:
                try:self.process.kill()
                except psutil.NoSuchProcess:pass

class Handler(BaseHTTPRequestHandler):
    server_version="OurNotesLocal/0.2"
    def log_message(self,*args):pass
    def send_json(self,value,status=200):
        data=json.dumps(value,ensure_ascii=False).encode()
        self.send_response(status);self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header('Cache-Control','no-store')
        self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
    def safe_host(self):return self.headers.get("Host")==self.server.authority
    def do_GET(self):
        if not self.safe_host():self.send_json({"error":"拒绝非本机访问"},403);return
        if self.path=="/api/state":self.send_json(self.server.app.state());return
        if self.path=='/api/preferences':self.send_json(self.server.app.preferences.read());return
        if self.path=="/api/catalog":
            self.send_json(self.server.app.catalog_view());return
        if self.path=="/api/library":self.send_json(self.server.app.library());return
        if self.path=="/api/images/cache":self.send_json(self.server.app.media.stats());return
        if self.path.startswith("/api/images/"):
            key=self.path.removeprefix("/api/images/")
            ref=self.server.app.catalog.media.get(key) if KEY.fullmatch(key) else None
            if ref is None:self.send_json({"error":"缩略图不在当前资料中"},404);return
            status,value=self.server.app.media.get(ref)
            if status!=200:self.send_json(value,status);return
            self.send_response(200);self.send_header("Content-Type","image/png");self.send_header("Content-Length",str(len(value)))
            self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
            self.end_headers();self.wfile.write(value);return
        if self.path.startswith("/api/"):self.send_json({"error":"接口不存在"},404);return
        if self.path=="/favicon.ico":self.send_response(204);self.end_headers();return
        root=Path(os.environ.get("OURNOTES_WEB",str(ROOT/"web/dist"))).resolve()
        relative=self.path.split("?",1)[0].lstrip("/") or "index.html"
        file=(root/relative).resolve()
        if not file.is_relative_to(root) or not file.is_file():self.send_json({"error":"页面不存在，请先构建前端"},404);return
        content=file.read_bytes();self.send_response(200)
        mime=mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        self.send_header("Content-Type",mime+"; charset=utf-8");self.send_header("Content-Length",str(len(content)))
        self.send_header("Content-Security-Policy","default-src 'self'; connect-src 'self' ipc: http://ipc.localhost; frame-src 'none'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Content-Type-Options","nosniff");self.end_headers();self.wfile.write(content)
    def do_POST(self):
        expected="http://"+self.server.authority
        if not self.safe_host() or self.headers.get("Origin",expected)!=expected or self.headers.get("X-Local-Token")!=self.server.app.token:
            # Closing a Windows socket with unread request bytes may reset it before
            # the browser receives 403. Drain only small, bounded rejected bodies.
            try:
                length=int(self.headers.get("Content-Length","0"))
                if 0<length<=4096:
                    self.connection.settimeout(.25);self.rfile.read(length)
            except (ValueError,OSError):pass
            self.send_json({"error":"本机页面授权已过期，请刷新"},403);return
        if self.headers.get("Content-Type","").split(";",1)[0]!="application/json":self.send_json({"error":"需要 JSON 输入"},415);return
        try:
            length=int(self.headers.get("Content-Length","0"))
            if not 0<length<=(64*1024 if self.path=='/api/preferences' else 20*1024*1024):raise InputError("请求体超出限制")
            self.connection.settimeout(10)
            value=json.loads(self.rfile.read(length))
            if self.path=='/api/preferences':result=self.server.app.preferences.save(value)
            elif self.path in ("/api/cards","/api/archive"):
                from local_app.manual import export,catalog
                app=self.server.app
                with app.lock:result=export(app.report) if self.path.endswith("archive") else catalog(app.catalog,app.report)
            elif self.path=="/api/component":
                from install_component import configure
                result=configure(value)
            elif self.path=="/api/import":
                if not isinstance(value.get("text"),str):raise InputError("请选择 OtoNote JSON 文件")
                result=self.server.app.import_account(value["text"].encode("utf-8"),value.get("confirmUnowned") is True)
            elif self.path.startswith("/api/library-updates/"):result=self.server.app.update_files(self.path.removeprefix("/api/library-updates/"),value)
            elif self.path.startswith('/api/account-sync/'):result=self.server.app.account_sync.handle(self.path.removeprefix('/api/account-sync/'),value)
            elif self.path=="/api/jobs":result=self.server.app.start(value)
            elif self.path=="/api/cultivation":result=self.server.app.revise(value)
            elif self.path.startswith('/api/p5/'):
                if not self.server.app.sync:raise InputError('此入口仅限独立实验版')
                action=self.path.removeprefix('/api/p5/')
                if action=='start':result=self.server.app.sync.start(value)
                elif action=='probe':result=self.server.app.sync.start(value,probe=True)
                elif action=='cancel':result=self.server.app.sync.cancel()
                elif action=='commit':result=self.server.app.sync.commit(value)
                else:raise InputError('离线实验操作不存在')
            elif self.path=="/api/cancel":result=self.server.app.cancel(value.get("id"),value.get("keepResults"))
            elif self.path=="/api/updates/check":result=self.server.app.updater.check()
            elif self.path=="/api/images/clear":result=self.server.app.media.clear()
            else:self.send_json({"error":"接口不存在"},404);return
            self.send_json(result)
        except BusyError as e:self.send_json({"error":str(e)},409)
        except InputError as e:self.send_json({"error":str(e)},400)
        except (ValueError,TypeError,KeyError,AttributeError):self.send_json({"error":"输入无效或版本不匹配；请检查 OtoNote 港澳台 JSON、养成字段和选择条件"},400)
        except Exception:self.send_json({"error":"本地操作未完成，请检查数据文件与后台构建"},500)

def serve(args):
    app=Application()
    server=LocalHTTPServer(("127.0.0.1",args.port),Handler);server.daemon_threads=True
    server.authority=f"127.0.0.1:{server.server_port}";server.app=app
    url="http://"+server.authority
    print(f"Our Notes 本地验证工具：{url}\n仅本机使用；关闭终端或 Ctrl+C 停止。",flush=True)
    app.updater.start()
    if args.open:webbrowser.open(url)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:app.close();server.server_close()

def main():
    parser=argparse.ArgumentParser();parser.add_argument("--port",type=int,default=18765);parser.add_argument("--open",action="store_true")
    args=parser.parse_args()
    with ComputeLease():serve(args)

if __name__=="__main__":main()
