"""Worker lifetime and interleaved candidate handling with isolated inputs."""
import sys
import shutil
import threading
import unittest
from unittest.mock import patch
import uuid
from pathlib import Path
from types import SimpleNamespace

import psutil

from local_app.compute_worker import ComputeWorker, MEMORY_LIMIT
from local_app.song_comparison import run


FAKE_WORKER = '''
import json, os, sys, time
for line in sys.stdin:
    command = json.loads(line)
    print(json.dumps({"type": "ack", "pid": os.getpid(), "value": command}), flush=True)
    if command == "wait":
        time.sleep(30)
    if command == "crash":
        sys.exit(2)
    if command == "pressure":
        time.sleep(.25)
        sys.exit(2)
    print(json.dumps({"type": "sessionEnd", "status": 0}), flush=True)
'''


class WorkerLifetimeTests(unittest.TestCase):
    def test_reuse_cancel_restart_crash_and_close(self):
        artifacts = Path(__file__).resolve().parents[1] / 'build/test'
        directory = artifacts / ('worker-test-' + uuid.uuid4().hex)
        directory.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, directory)
        worker = ComputeWorker(getattr(sys, '_base_executable', sys.executable), ['-c', FAKE_WORKER], directory)
        self.addCleanup(worker.close)
        records = []
        def send(value):
            return worker.execute(value, records.append, lambda: None, 4)
        self.assertEqual(send('first')['reason'], 'exited')
        self.assertEqual(send('second')['reason'], 'exited')
        self.assertEqual(records[0]['pid'], records[1]['pid'])
        pid = records[0]['pid']

        cancelled = threading.Event()
        self.assertEqual(worker.execute('wait', lambda _: cancelled.set(),
            lambda: 'cancelled' if cancelled.is_set() else None, 4)['reason'], 'cancelled')
        self.assertFalse(psutil.pid_exists(pid))
        self.assertEqual(send('new')['reason'], 'exited')
        with self.assertRaisesRegex(RuntimeError, '意外退出'):
            send('crash')
        # Simulate the Windows job limit without actually exhausting memory.
        with patch.object(psutil.Popen, 'memory_info', return_value=SimpleNamespace(
                private=MEMORY_LIMIT-1024, rss=MEMORY_LIMIT//2)):
            self.assertEqual(send('pressure')['reason'], 'memoryLimit')
        self.assertEqual(send('again')['reason'], 'exited')
        process = worker.child
        worker.close()
        self.assertIsNotNone(process.poll())


class ParallelSongTests(unittest.TestCase):
    def test_interleaved_trial_results_remain_bound_to_their_songs(self):
        for keep in (False, True):
            with self.subTest(keep=keep):
                job = {'_cancel': threading.Event(), '_keepResults': keep, 'notices': []}
                progress = []
                packets = []

                def execute(report, request, receive, **kwargs):
                    for index in (2, 0, 1):
                        receive(dict(type='songBegin', index=index, songIndex=index))
                    for index in (1, 2, 0):
                        receive(dict(type='result', songIndex=index,
                                     teams=[{'maxScoreExact': {'numerator': str(100 + index), 'denominator': '1'}}],
                                     search={'optimality': 'proven', 'completion': 'Complete', 'visited': index + 1}))
                        if keep and index == 2:
                            job['_cancel'].set()
                            return {'reason': 'cancelled'}
                        receive(dict(type='songEnd', index=index, songIndex=index))
                        progress.append(job['songProgress']['done'])
                    return {'reason': 'exited'}

                app = SimpleNamespace(lock=threading.RLock(), compute_worker=SimpleNamespace(threads=3),
                                      execute=execute, closing=False)
                params = dict(mode='trial', goal='score', budgetMs=3000, difficulty='EXPERT', omittedSongs=[],
                              candidateSongs=[dict(mode='trial', musicId=i, scoreId=i + 10, trialMusicId=i)
                                              for i in (1, 2, 3)])
                self.assertEqual(run(app, job, {}, params, packets.append)['reason'], 'exited')
                result = packets[0]
                self.assertEqual(result['teams'][0]['musicId'], 3)
                self.assertEqual(result['search']['visited'], 5 if keep else 6)
                self.assertEqual(result['search']['optimality'], 'unproven' if keep else 'proven')
                self.assertEqual(progress, [1] if keep else [1, 2, 3])
