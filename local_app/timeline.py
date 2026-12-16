"""Source-verified dates and remote HTTP clock; never classify by local wall time."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import time
import math
import threading
import psutil

JST=timezone(timedelta(hours=9))
TAIPEI=timezone(timedelta(hours=8))
TIME_SOURCE="https://github.com/haneoka-gakuen/haneoka/blob/95c91e66e51450ae5e83c0a2a5b57fdb2a082821/scripts/core/master_values.py"

def master_epoch(value):
    parsed=datetime.strptime(value,"%Y/%m/%d %H:%M:%S").replace(tzinfo=JST)
    return int(parsed.timestamp()*1000)

def verify_event(row):
    start,end=master_epoch(row["_startAt"]),master_epoch(row["_endAt"])
    if end<=start:raise ValueError("活动时间窗口无效")
    return {"startMs":start,"endMs":end,"timeZone":"Asia/Taipei",
            "start":datetime.fromtimestamp(start/1000,TAIPEI).strftime("%Y/%m/%d %H:%M:%S UTC+08:00"),
            "end":datetime.fromtimestamp(end/1000,TAIPEI).strftime("%Y/%m/%d %H:%M:%S UTC+08:00"),
            "timeEvidence":"MasterEvent"}

class RemoteClock:
    def __init__(self):
        self.anchor=None;self.epoch=None;self.source=None;self.uncertainty=None
        self.lock=threading.RLock()
    def observe(self,headers,url,elapsed):
        h={k.lower():v for k,v in headers.items()}
        stamp=parsedate_to_datetime(h.get("date",""))
        age=int(h.get("age","0"))
        if stamp.tzinfo is None or not 0<=age<=300 or not 0<=elapsed<=15:raise ValueError("远端校时响应不可靠")
        with self.lock:
            self.epoch=int(stamp.timestamp()*1000)+age*1000
            # Be conservative about intermediaries that rewrite Date while preserving Age.
            self.anchor=time.monotonic();self.source=url;self.uncertainty=1000+(elapsed+age)*1000
    def now(self):
        with self.lock:
            if self.anchor is None or not 0<=time.monotonic()-self.anchor<3600:return None
            return self.epoch+(time.monotonic()-self.anchor)*1000
    def snapshot(self):
        """Monotonic anchors are reusable across processes, only in the same boot."""
        with self.lock:
            return {'bootTime':psutil.boot_time(),'anchor':self.anchor,'epoch':self.epoch,
                    'source':self.source,'uncertainty':self.uncertainty}
    def restore(self,record):
        try:
            boot,anchor,epoch,uncertainty=(record[k] for k in ('bootTime','anchor','epoch','uncertainty'))
            if not all(type(v) in (int,float) and math.isfinite(v) for v in (boot,anchor,epoch,uncertainty)):return False
            if abs(boot-psutil.boot_time())>1 or not 0<=time.monotonic()-anchor<3600:return False
            if epoch<=0 or not 1000<=uncertainty<=316000 or not isinstance(record['source'],str):return False
            with self.lock:
                self.anchor=anchor;self.epoch=epoch;self.source=record['source'];self.uncertainty=uncertainty
            return True
        except (KeyError,TypeError):return False
    def state(self):
        now=self.now()
        return {"verified":now is not None,"nowMs":now,"source":self.source,"uncertaintyMs":self.uncertainty,
                "note":"HTTPS 公开资料站校时，非游戏服务器授时；未使用本机墙钟猜测活动"}
    def classify(self,start,end):
        now=self.now()
        if now is None:return "unknown"
        uncertainty=self.uncertainty or 0
        if abs(now-start)<=uncertainty or abs(now-end)<=uncertainty:return "uncertain"
        return "future" if now<start else "history" if now>=end else "current"
