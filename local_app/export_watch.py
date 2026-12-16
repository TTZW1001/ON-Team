"""Explicit, session-only, nonrecursive detection of new OtoNote exports.

No recursive walk, pre-existing file reads, remote paths, links, or automatic import.
"""
import os
import hashlib
from pathlib import Path
import re
import stat
import threading
import uuid
from local_app.onboarding import read_profile,raw_export_summary
from adapters.otonote import InputError

NAME=re.compile(r"(?:otonote-personal-growth|ournotes-growth)(?:[ _-]?\([0-9]{1,5}\)|[-_][0-9-]{1,32})?\.json",re.I)
LIMIT=16*1024**2

def reparse(s):return bool(getattr(s,"st_file_attributes",0)&0x400) or stat.S_ISLNK(s.st_mode)
def signature(s):return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
def local_drive(path):
    if os.name!="nt":return True
    import ctypes
    from ctypes import wintypes
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    kernel.GetDriveTypeW.argtypes=[wintypes.LPCWSTR];kernel.GetDriveTypeW.restype=wintypes.UINT
    return kernel.GetDriveTypeW(path.anchor) in (2,3,6) # removable, fixed, RAM; never mapped network drives
def folder_path(value):
    if not isinstance(value,str) or not value.strip() or len(value)>500:raise InputError("请填写要监测的下载文件夹地址")
    value=value.strip().strip('"')
    path=Path(value)
    if (not path.is_absolute() or value.startswith(("\\\\","//")) or (os.name=="nt" and (len(path.drive)!=2 or ":" in str(path)[2:]))):
        raise InputError("请选择本机磁盘上的下载文件夹，不支持网络位置或特殊路径")
    if path==Path(path.anchor) or ".." in path.parts:raise InputError("请选择具体的下载文件夹，不能监测整个磁盘")
    if not local_drive(path):raise InputError("请选择本机磁盘上的下载文件夹，不支持映射的网络磁盘")
    try:
        for part in (path,*path.parents):
            if reparse(part.lstat()):raise InputError("不能监测链接或重定向文件夹，请选择普通本机文件夹")
        if not path.is_dir():raise InputError("没有找到这个文件夹，请从文件资源管理器复制文件夹地址")
    except OSError:raise InputError("无法访问这个文件夹，请检查地址及访问权限") from None
    return path

def safe_read(folder,name,expected):
    """Open without following Windows reparse points; deny concurrent writes.

    Verify the handle's final local path before reading, not just its input name.
    """
    if not NAME.fullmatch(name):raise InputError("不是支持的导出文件名")
    folder=folder_path(str(folder));path=folder/name
    before=path.lstat()
    if reparse(before) or not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or signature(before)!=expected or not 0<before.st_size<=LIMIT:
        raise InputError("导出尚未完成或文件类型不支持")
    if os.name=="nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt
        kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        kernel.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
        kernel.CreateFileW.restype=wintypes.HANDLE
        handle=kernel.CreateFileW(str(path),0x80000000,1,None,3,0x00200000|0x08000000,None)
        if handle==ctypes.c_void_p(-1).value:raise OSError("文件仍在下载或无法读取")
        try:
            kernel.GetFinalPathNameByHandleW.argtypes=[wintypes.HANDLE,wintypes.LPWSTR,wintypes.DWORD,wintypes.DWORD]
            kernel.GetFinalPathNameByHandleW.restype=wintypes.DWORD
            buffer=ctypes.create_unicode_buffer(32768)
            count=kernel.GetFinalPathNameByHandleW(handle,buffer,len(buffer),0)
            final=buffer.value
            if not count or count>=len(buffer) or not final.startswith("\\\\?\\") or final.startswith("\\\\?\\UNC\\") or Path(final[4:])!=path:
                raise InputError("文件位置已变化，请重新选择下载文件夹")
            fd=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY);handle=None
        finally:
            if handle is not None:
                kernel.CloseHandle.argtypes=[wintypes.HANDLE];kernel.CloseHandle(handle)
    else:fd=os.open(path,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0))
    with os.fdopen(fd,"rb") as stream:
        start=os.fstat(stream.fileno())
        if signature(start)!=expected or reparse(start) or start.st_nlink!=1:raise InputError("导出文件已变化")
        raw=stream.read(LIMIT+1);end=os.fstat(stream.fileno())
    if len(raw)>LIMIT or signature(end)!=expected or signature(path.lstat())!=expected:raise InputError("导出文件仍在变化，请等下载完成")
    # UTF-8 BOM is part of the private source hash. Validation does not execute content.
    text=raw.decode('utf-8-sig')
    if raw_export_summary(text) is None:read_profile(text)
    return raw

class ExportWatch:
    def __init__(self,on_candidate=None):
        self.lock=threading.RLock();self.folder=None;self.known={};self.stable={};self.failures={};self.candidate=None;self.generation=0
        self.message="未开启文件夹监测";self.stop=threading.Event();self.wake=threading.Event();self.thread=None
        self.on_candidate=on_candidate
    def entries(self,folder):
        result={};count=0
        with os.scandir(folder) as entries:
            for entry in entries:
                count+=1
                if count>5000:raise InputError("这个文件夹文件过多，请选择较小的下载文件夹或直接选择 JSON")
                if len(entry.name)>160 or not NAME.fullmatch(entry.name):continue
                # CPython <=3.12 Windows DirEntry.stat can report zero identity
                # and link counts. lstat obtains the real file identity instead.
                s=(folder/entry.name).lstat()
                if reparse(s) or not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or not 0<s.st_size<=LIMIT:continue
                result[entry.name]=signature(s)
                if len(result)>100:raise InputError("导出文件过多，请直接选择需要更新的 JSON")
        return result
    def configure(self,value):
        if value.get("enabled")is not True:
            with self.lock:
                self.folder=None;self.known={};self.stable={};self.failures={};self.candidate=None;self.generation+=1;self.message="文件夹监测已停止"
            self.wake.set();return self.state()
        if value.get("consent")is not True:raise InputError("请先同意监测你指定的文件夹")
        folder=folder_path(value.get("folder"));known=self.entries(folder)
        with self.lock:
            self.folder=folder;self.known=known;self.stable={};self.failures={};self.candidate=None;self.generation+=1
            self.message="正在等待新导出并自动更新卡库；已有文件不会读取。关闭程序后监测停止。"
            if self.thread is None:
                self.thread=threading.Thread(target=self.run,daemon=True);self.thread.start()
        self.wake.set();return self.state()
    def state(self):
        with self.lock:return {"enabled":self.folder is not None,"folder":str(self.folder) if self.folder else "", "message":self.message,
            "candidate":None if self.candidate is None else {"id":self.candidate["id"],"name":self.candidate["name"]}}
    def tick(self):
        with self.lock:folder=self.folder;generation=self.generation
        if folder is None:return
        try:
            folder_path(str(folder));entries=self.entries(folder)
            with self.lock:
                if generation!=self.generation:return
                self.known={n:s for n,s in self.known.items() if n in entries}
                self.stable={n:s for n,s in self.stable.items() if n in entries}
                self.failures={n:s for n,s in self.failures.items() if n in entries}
            for name,sig in entries.items():
                with self.lock:
                    if generation!=self.generation or self.stop.is_set():return
                    if self.known.get(name)==sig:continue
                    previous=self.stable.get(name);self.stable[name]=sig
                    if previous!=sig:self.failures.pop(name,None)
                if previous!=sig:continue # same identity, size and mtime over two polls
                try:raw=safe_read(folder,name,sig)
                except OSError:
                    # A completed-size file may still be locked by the browser.
                    # Bounded retries for that unchanged file, never login/network retries.
                    with self.lock:
                        if generation==self.generation:
                            attempts=self.failures.get(name,0)+1;self.failures[name]=attempts
                            if attempts>=8:self.known[name]=sig
                            self.message="等待浏览器完成文件写入；仍失败时可直接选择导出的 JSON。"
                    continue
                except (ValueError,UnicodeError):
                    with self.lock:
                        if generation==self.generation:
                            self.known[name]=sig;self.message="发现的文件尚未就绪或不是兼容卡库；可下载完成后重新导出，或直接选择文件。"
                    continue
                with self.lock:
                    if generation!=self.generation:return
                    self.known[name]=sig
                    self.candidate={"id":uuid.uuid4().hex,"name":name,"raw":raw}
                    self.message="发现新的卡库导出，请查看差异；尚未修改卡库。"
                break # at most one private file is read per poll
        except (OSError,ValueError):
            with self.lock:
                if generation==self.generation:
                    self.folder=None;self.candidate=None;self.known={};self.stable={};self.failures={};self.generation+=1
                    self.message="监测位置无法安全访问，已停止。请重新选择文件夹或直接选择 JSON。"
    def selected(self,identity):
        with self.lock:
            if not self.candidate or self.candidate["id"]!=identity:raise InputError("发现的文件已变化，请重新查看差异")
            return {"name":self.candidate["name"],"text":self.candidate["raw"].decode("utf-8")}
    def acknowledge(self,source_sha):
        with self.lock:
            if self.candidate and hashlib.sha256(self.candidate["raw"]).hexdigest()==source_sha:
                self.candidate=None;self.message="上次导出已确认，继续等待新的卡库导出。"
    def notice(self,identity,message):
        with self.lock:
            if self.candidate is None or self.candidate['id']==identity:
                self.candidate=None;self.message=message
    def is_candidate(self,identity):
        with self.lock:return self.folder is not None and self.candidate is not None and self.candidate['id']==identity and not self.stop.is_set()
    def run(self):
        while not self.stop.is_set():
            self.wake.wait(2);self.wake.clear()
            if self.stop.is_set():break
            self.tick()
            candidate=self.state()['candidate']
            if candidate and self.on_candidate is not None:
                self.on_candidate(candidate['id'])
    def close(self):self.stop.set();self.wake.set()
