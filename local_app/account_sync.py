"""Coordinates native account reads. HTTP never receives passwords or sessions."""
import copy
import hashlib
import re
import json
import secrets
import threading
import uuid
import time
from adapters.otonote import InputError
from research.growth_sync_adapter import MissingCardData

PHASES={'discovering':'正在连接游戏服务器…','sdk_login':'正在验证账号…',
        'checking_existing_account':'正在确认游戏角色…','game_login':'正在连接账号…','reading_growth':'正在读取卡库…'}

class AccountSync:
    def __init__(self,app):self.app=app;self.job=None;self.lock=threading.RLock();self.owned=False
    def saved_pending(self):
        report=self.app.report
        if not report.get('rawImport',{}).get('skipped'):return None
        source=report.get('source',{})
        key=source.get('sha256','')
        if source.get('kind')!='direct_game_read' or not re.fullmatch('[a-f0-9]{64}',key):return None
        return key

    def rematch_saved(self):
        # Caller holds the library gate and app lock. Never start a login.
        key=self.saved_pending()
        if key is None:raise InputError('当前卡库没有待匹配的记录')
        path=self.app.directory/'imports'/(key+'.json')
        if path.is_symlink() or not path.is_file() or path.stat().st_size>16*1024**2:
            raise InputError('原始养成记录不可用')
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=key:raise InputError('原始养成记录校验失败')
        return self.app.library_updates.update({'name':'重新匹配已保存的养成','text':raw.decode('utf-8')},rematch=True)

    def has_local_card(self):
        return any(row['kind'] in ('members','snaps') and str(row['id']) in self.app.catalog.cards[row['kind']]
                   for row in self.app.report['rawImport']['skipped'])

    def auto_rematch(self):
        app=self.app
        if (not app.experimental or not self.saved_pending() or app.closing
                or app.journal.data.get('rematchDeclined') or app.library_updates.pending):
            return 0
        pending=app.report['rawImport']['skipped']
        if not self.has_local_card():
            return 0
        try:
            self.rematch_saved()
        except (ValueError,OSError,RuntimeError):
            # A failed optional rematch must not undo a verified dataset activation.
            return 0
        return len(pending)-len(app.report['rawImport']['skipped'])

    def state(self):
        with self.lock:
            if self.job and self.job['status'] in ('running','preview','needs-data'):
                return {k:copy.deepcopy(v) for k,v in self.job.items() if not k.startswith('_')}
            if self.saved_pending():
                ready=self.has_local_card()
                return {'status':'needs-data','message':'有待重新匹配的养成记录','localMatch':ready}
            return {k:copy.deepcopy(v) for k,v in (self.job or {}).items() if not k.startswith('_')} or None
    def handle(self,action,value):
        fields={'begin':set(),'resume':set(),'progress':{'id','ticket','phase'},'preview':{'id','ticket','snapshot'},'apply':{'id','ticket','snapshot'},'stop':{'id','ticket','cancelled'}}
        if action not in fields or not isinstance(value,dict) or set(value)-fields[action]:raise InputError('账号更新请求无效')
        if not self.app.experimental:raise InputError('请使用本机整合版本更新账号')
        if action=='resume':
            with self.lock:
                job=self.job
                if job and job['status']=='needs-data' and '_snapshot' in job and time.monotonic()-job['_started']<=600:
                    if job['_revision']!=self.app.report['snapshot']['revision']:
                        raise InputError('卡库已修改，请重新读取，避免覆盖新修改')
                    if not self.app.gate.acquire(False):raise InputError('请先等待或取消当前任务')
                    self.owned=True;job.update(status='running',message='正在重新核对读取结果…')
                    job['_dataset']=self.app.catalog.data_sha
                    request={'id':job['id'],'ticket':job['_ticket'],'snapshot':job['_snapshot']}
                else:
                    if job and job.get('_snapshot') is not None:job.pop('_snapshot')
                    request=None
            if request is not None:return self.handle('apply' if job.get('_automatic') else 'preview',request)
            if not self.app.gate.acquire(False):raise InputError('请先等待或取消当前任务')
            try:
                with self.app.lock:
                    return self.rematch_saved()
            finally:self.app.gate.release()
        if action=='begin':
            if not self.app.gate.acquire(False):raise InputError('请先等待或取消当前任务')
            with self.lock:
                self.owned=True
                self.job={'id':uuid.uuid4().hex,'status':'running','message':'正在准备读取账号…',
                    '_ticket':secrets.token_urlsafe(32),'_revision':self.app.report['snapshot']['revision'],'_dataset':self.app.catalog.data_sha,'_started':time.monotonic()}
                result={'id':self.job['id'],'ticket':self.job['_ticket']}
            with self.app.lock:self.app.library_updates.pending=None
            timer=threading.Timer(135,lambda:self.finish(result,'failed','读取超时，卡库没有改变。'));timer.daemon=True;timer.start()
            return result
        with self.lock:
            if not self.job or (self.job['status']!='running' and not(action=='stop' and self.job['status'] in ('preview','needs-data'))) or value.get('id')!=self.job['id'] or not secrets.compare_digest(str(value.get('ticket','')),self.job['_ticket']):
                raise InputError('这次读取已经结束，请重新点击更新')
            job=self.job
            if action=='apply':job['_automatic']=True
        if action=='progress':
            phase=value.get('phase')
            if phase not in PHASES:raise InputError('读取进度无效')
            with self.lock:job['message']=PHASES[phase]
            return {'accepted':True}
        if action=='stop':
            if job['status'] in ('preview','needs-data'):
                with self.app.lock:
                    pending=self.app.library_updates.pending
                    if pending and pending.get('id')==job.get('_previewId'):self.app.library_updates.pending=None
                with self.lock:
                    job.pop('_snapshot',None)
                    job.update(status='cancelled' if value.get('cancelled') is True else 'failed',message='本次读取未应用，卡库没有改变。')
                return {'accepted':True}
            self.finish(value,'cancelled' if value.get('cancelled') is True else 'failed',
                '已取消，卡库没有改变。' if value.get('cancelled') is True else '读取未完成，卡库没有改变。')
            return {'accepted':True}
        try:
            if action=='apply':
                with self.lock:job['message']='正在检查并自动保存卡库…'
            raw=json.dumps(value.get('snapshot'),ensure_ascii=False,allow_nan=False)
            if len(raw.encode())>4*1024**2:raise InputError('读取结果超过安全限制')
            with self.app.lock:
                if job['_revision']!=self.app.report['snapshot']['revision'] or job['_dataset']!=self.app.catalog.data_sha:raise InputError('卡库或游戏资料已变化，请重新读取')
                if action=='apply':
                    result=self.app.library_updates.update({'name':'本次账号读取','text':raw},cancel=lambda:job['status']!='running' or self.app.closing)
                else:result=self.app.library_updates.preview({'name':'本次账号读取','text':raw})
            if action=='apply':self.finish(value,'updated',result['message'])
            else:
                with self.lock:job['_previewId']=result['id']
                self.finish(value,'preview','读取完成，研究预览未应用。')
            return result
        except MissingCardData as error:
            # A bounded, strict-schema growth-only response remains in memory,
            # never on disk. Updating public data can retry preview, not login.
            with self.lock:job['_snapshot']=copy.deepcopy(value['snapshot'])
            def expire():
                with self.lock:
                    if self.job is job:job.pop('_snapshot',None)
            timer=threading.Timer(max(0,600-(time.monotonic()-job['_started'])),expire);timer.daemon=True;timer.start()
            self.finish(value,'needs-data',str(error))
            return {'needsDataUpdate':True,'message':str(error),'missingCards':error.counts}
        except Exception:
            self.finish(value,'failed','读取结果未通过检查，原卡库已保留。');raise
    def finish(self,value,status,message):
        with self.lock:
            if self.job and self.job['id']==value.get('id') and self.job['status']=='running':
                self.job.update(status=status,message=message)
                if status!='needs-data':self.job.pop('_snapshot',None)
                if self.owned:self.owned=False;self.app.gate.release()
    def close(self):
        if self.job:
            self.finish(self.job,'cancelled','已关闭，卡库没有改变。')
            with self.lock:self.job.pop('_snapshot',None)
