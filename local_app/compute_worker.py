"""Session transport for the native desktop worker."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time

import psutil

from local_app.resource import WorkerJob


MEMORY_LIMIT = 768 * 1024**2


def parallelism():
    process = psutil.Process()
    available = len(process.cpu_affinity()) if hasattr(process, 'cpu_affinity') else (psutil.cpu_count() or 1)
    # Allow space for the UI and system, and keep an aggregate budget for the
    # loaded dataset plus each solver's independent temporary tables.
    memory = max(1, (min(MEMORY_LIMIT, psutil.virtual_memory().available // 2) - 192 * 1024**2) // (96 * 1024**2))
    return max(1, min(6, available - 2, memory))


class ComputeWorker:
    def __init__(self, binary, args, directory):
        self.command = [str(binary), *args, '--session']
        self.directory = Path(directory)
        self.arena_threads = parallelism()
        self.threads = min(self.arena_threads, 4)
        self.lock = threading.Lock()
        self.closed = False
        self.reading = False
        self.child = None
        self.job = None

    def _start(self):
        with self.lock:
            if self.closed:
                return None
            if self.child is not None and self.child.poll() is None:
                return self.child
            self._dispose()
            flags = (subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS) if os.name == 'nt' else 0
            self.child = psutil.Popen(
                self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=self.directory, creationflags=flags, text=True, encoding='utf-8',
                env={**os.environ, 'OURNOTES_WORKER_THREADS': str(self.threads),
                     'OURNOTES_ARENA_THREADS': str(self.arena_threads)},
            )
            try:
                self.job = WorkerJob(self.child.pid)
            except OSError:
                self._dispose()
                raise
            return self.child

    def _dispose(self):
        if self.child is not None:
            try:
                if self.child.poll() is None:
                    self.child.kill()
            except psutil.NoSuchProcess:
                pass
            self.child.wait(timeout=3)
            try:
                self.child.stdin.close()
            except BrokenPipeError:
                pass
            self.child.stdout.close()
            self.child = None
        if self.job is not None:
            self.job.close()
            self.job = None

    def close(self):
        with self.lock:
            self.closed = True
            if self.child is not None and self.child.poll() is None:
                # The reader owns its pipe until it observes EOF.
                try:
                    self.child.kill()
                except psutil.NoSuchProcess:
                    pass
            if not self.reading:
                self._dispose()

    def execute(self, command, receive, interrupt, wall):
        start = time.monotonic()
        reason = interrupt()
        if reason:
            return {'reason': reason, 'elapsedMs': 0, 'peakRssMiB': 0}
        with self.lock:
            self.reading = True
        child = None
        stop = threading.Event()
        observer = None
        peak = 0
        peak_private = 0
        healthy = False

        def monitor():
            nonlocal peak, peak_private, reason
            while not stop.wait(.025):
                try:
                    memory = child.memory_info()
                    rss = memory.rss
                    peak_private = max(peak_private, getattr(memory, 'private', 0))
                    peak = max(peak, rss)
                    reason = interrupt()
                    if reason is None and wall is not None and time.monotonic() - start > wall:
                        reason = 'wallLimit'
                    if reason is None and rss > MEMORY_LIMIT:
                        reason = 'memoryLimit'
                    if reason is not None:
                        child.kill()
                        return
                except psutil.NoSuchProcess:
                    return

        try:
            child = self._start()
            if child is None:
                return {'reason': 'cancelled', 'elapsedMs': 0, 'peakRssMiB': 0}
            observer = threading.Thread(target=monitor, daemon=True)
            observer.start()
            try:
                child.stdin.write(json.dumps(command, ensure_ascii=False, separators=(',', ':')) + '\n')
                child.stdin.flush()
            except BrokenPipeError:
                if not (reason or interrupt()):
                    raise RuntimeError('计算核心未能接收请求') from None
            else:
                while line := child.stdout.readline(2 * 1024**2 + 1):
                    if len(line) > 2 * 1024**2:
                        raise RuntimeError('后台消息超出限制')
                    packet = json.loads(line)
                    if packet.get('type') == 'sessionEnd':
                        healthy = True
                        if packet['status'] != 0:
                            raise RuntimeError('计算核心拒绝了当前输入，请查看卡库问题或更换受支持场景')
                        break
                    receive(packet)
            reason = reason or interrupt()
            if not healthy and not reason:
                # Windows applies the job limit to committed private memory,
                # which can reach the limit while the working set is smaller.
                if peak_private >= MEMORY_LIMIT * .95:
                    reason = 'memoryLimit'
                else:
                    raise RuntimeError('计算进程意外退出')
            return {'reason': reason or 'exited', 'elapsedMs': (time.monotonic() - start) * 1000,
                    'peakRssMiB': peak / 1024**2}
        finally:
            stop.set()
            if observer is not None:
                observer.join()
            with self.lock:
                self.reading = False
                if self.closed or not healthy or (child is not None and child.poll() is not None):
                    self._dispose()
