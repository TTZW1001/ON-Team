"""Experimental service uses a native Tauri child and existing library transactions."""
import copy
import json
import os
import subprocess
import threading
import time
import uuid
import psutil
from adapters.otonote import InputError
from local_app.resource import WorkerJob

class Controller:
    def __init__(self,app):self.app=app;self.job=None;self.process=None;self.lock=threading.RLock()
    def state(self):
        with self.lock:return {k:copy.deepcopy(v) for k,v in (self.job or {}).items() if not k.startswith('_')} or None
    def start(self,value,probe=False):
        if not isinstance(value,dict) or set(value)-{'component','scenario','text'}:raise InputError('离线原型不接受账号、密码或其他字段')
        if not isinstance(value.get('component'),str) or not value['component'].strip():raise InputError('请选择本机上游组件目录')
        if len(json.dumps(value).encode())>17*1024**2:raise InputError('离线快照过大')
        if not self.app.gate.acquire(False):raise InputError('请先结束当前后台任务')
        with self.lock:
            self.app.library_updates.pending=None
            self.job={'id':uuid.uuid4().hex,'status':'running','message':'正在检查本机组件及离线版本协商…','canCommit':False,'_stop':threading.Event(),
                '_revision':self.app.report['snapshot']['revision'],'_dataset':self.app.catalog.data_sha}
            threading.Thread(target=self.work,args=(dict(value),self.job,probe),daemon=True).start()
            return self.state()
    def cancel(self):
        with self.lock:
            if self.job and self.job['status']=='running':self.job['_stop'].set()
        return self.state()
    def close(self):
        self.cancel()
        with self.lock:p=self.process
        if p and p.poll() is None:
            try:p.kill()
            except psutil.NoSuchProcess:pass
    def work(self,value,job,probe=False):
        p=None;resource=None
        try:
            c=self.app.catalog;value['catalogDir']=str(c.path.parent) if c.manifest else None
            value.setdefault('scenario','normal')
            flags=subprocess.CREATE_NO_WINDOW|subprocess.BELOW_NORMAL_PRIORITY_CLASS
            env={k:os.environ[k] for k in ('SystemRoot','WINDIR','TEMP','TMP','PATH','OURNOTES_BASELINE','PYTHONUTF8','PYTHONIOENCODING') if k in os.environ}
            if probe:value={'component':value['component'],'action':'probe'}
            p=psutil.Popen([str(self.app.binary),'--auth-once' if probe else '--sync-offline'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                creationflags=flags,env=env,cwd=self.app.directory)
            resource=WorkerJob(p.pid);p.cpu_affinity(psutil.Process().cpu_affinity()[:1])
            with self.lock:self.process=p
            # communicate drains bounded worker output while allowing the monitor to cancel the whole native subtree.
            done=threading.Event();answer={}
            def io():
                try:answer['raw']=p.communicate(json.dumps(value).encode())[0]
                except OSError:answer['raw']=b''
                finally:done.set()
            threading.Thread(target=io,daemon=True).start();started=time.monotonic();peak=0
            while not done.wait(.03):
                try:peak=max(peak,p.memory_info().rss)
                except psutil.NoSuchProcess:pass
                if job['_stop'].is_set() or self.app.closing or time.monotonic()-started>12:
                    resource.close();resource=None;p.wait(3);done.wait(3)
                    with self.lock:job.update(status='cancelled' if job['_stop'].is_set() or self.app.closing else 'timeout',message='已取消并清理同步进程' if job['_stop'].is_set() or self.app.closing else '离线同步超时，进程已清理；卡库未改变')
                    return
            if job['_stop'].is_set():job.update(status='cancelled',message='已取消，未修改卡库');return
            raw=answer.get('raw',b'')
            if len(raw)>18*1024**2:raise InputError('离线组件输出超过限制')
            messages=[json.loads(line) for line in raw.splitlines() if line]
            error=next((m['message'] for m in messages if m.get('type')=='error'),None)
            if error:raise InputError(error)
            if probe:
                result=next(m['value'] for m in messages if m.get('type')=='authProbe')
                with self.lock:job.update(status='checked',message=result['message'],checks=[{'name':'本机组件','value':f"Python {result['python']} / gRPC {result['grpc']}"}],canCommit=False)
                return
            result=next(m['value'] for m in messages if m.get('type')=='result')
            view=self.app.library_updates.preview_snapshot(result['incoming'],cancel=job['_stop'])
            validation=view['validation']
            with self.lock:
                job.update(status='preview',message='离线预览已生成；来源证据不足，不能应用到卡库',
                    preview=view,checks=result['checks'],negotiation=result['negotiation'],validation=validation,componentVersion=result['componentVersion'],
                    metrics={'elapsedMs':(time.monotonic()-started)*1000,'nativePeakSampledRssMiB':peak/1024**2})
        except Exception as e:
            with self.lock:
                if job['_stop'].is_set():job.update(status='cancelled',message='已取消，未修改卡库')
                else:job.update(status='failed',message=str(e) if isinstance(e,InputError) else '离线检查未完成，现有卡库已保留')
        finally:
            if resource:resource.close()
            if p:
                if p.poll() is None:p.kill()
                p.wait(3)
            with self.lock:self.process=None
            self.app.gate.release()
    def commit(self,value):
        # No browser-supplied field can turn simulated evidence into verified provenance.
        raise InputError('本阶段仅离线预览；未验证区服、来源版本、解码布局、TGW 阈值及所属账号，禁止提交')
