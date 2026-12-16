"""Prevent simultaneous app/build instances and tie worker lifetime to its parent on Windows."""
import os
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

class ComputeLease:
    def __enter__(self):
        path=Path(os.environ.get("OURNOTES_COMPUTE_LOCK",str(ROOT/"build/test/compute.lock")));path.parent.mkdir(parents=True,exist_ok=True)
        self.file=path.open("a+b");self.file.seek(0)
        if path.stat().st_size==0:self.file.write(b"0");self.file.flush()
        self.file.seek(0)
        try:
            if os.name=="nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            raise RuntimeError("已有本地服务或构建正在运行。请先关闭其终端；不会并行启动高负载任务。") from None
        return self
    def __exit__(self,*args):
        if os.name=="nt":
            import msvcrt
            self.file.seek(0);msvcrt.locking(self.file.fileno(),msvcrt.LK_UNLCK,1)
        self.file.close()

class WorkerJob:
    def __init__(self,pid):
        self.handle=None
        if os.name!="nt":return
        import ctypes as c
        from ctypes import wintypes as w
        class Basic(c.Structure):
            _fields_=[("processTime",c.c_longlong),("jobTime",c.c_longlong),("flags",w.DWORD),
                ("minWorking",c.c_size_t),("maxWorking",c.c_size_t),("active",w.DWORD),
                ("affinity",c.c_size_t),("priority",w.DWORD),("scheduling",w.DWORD)]
        class IO(c.Structure):_fields_=[(name,c.c_ulonglong) for name in ["readOp","writeOp","otherOp","readBytes","writeBytes","otherBytes"]]
        class Extended(c.Structure):
            _fields_=[("basic",Basic),("io",IO),("processMemory",c.c_size_t),("jobMemory",c.c_size_t),
                      ("peakProcessMemory",c.c_size_t),("peakJobMemory",c.c_size_t)]
        kernel=c.WinDLL("kernel32",use_last_error=True)
        kernel.CreateJobObjectW.argtypes=[c.c_void_p,w.LPCWSTR];kernel.CreateJobObjectW.restype=w.HANDLE
        kernel.SetInformationJobObject.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD];kernel.SetInformationJobObject.restype=w.BOOL
        kernel.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];kernel.OpenProcess.restype=w.HANDLE
        kernel.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE];kernel.AssignProcessToJobObject.restype=w.BOOL
        kernel.CloseHandle.argtypes=[w.HANDLE];kernel.CloseHandle.restype=w.BOOL
        job=kernel.CreateJobObjectW(None,None)
        if not job:raise c.WinError(c.get_last_error())
        limits=Extended();limits.basic.flags=0x2000|0x100 # KILL_ON_JOB_CLOSE, PROCESS_MEMORY
        limits.processMemory=768*1024**2
        process=None
        try:
            if not kernel.SetInformationJobObject(job,9,c.byref(limits),c.sizeof(limits)):raise c.WinError(c.get_last_error())
            process=kernel.OpenProcess(0x0100|0x0001,False,pid) # SET_QUOTA | TERMINATE
            if not process or not kernel.AssignProcessToJobObject(job,process):raise c.WinError(c.get_last_error())
        except Exception:
            kernel.CloseHandle(job);raise
        finally:
            if process:kernel.CloseHandle(process)
        self.handle=job;self.kernel=kernel
    def close(self):
        if self.handle:self.kernel.CloseHandle(self.handle);self.handle=None
