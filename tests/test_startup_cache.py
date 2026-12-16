"""Restart freshness and clock independence, without network or account data."""
import json
from pathlib import Path
import shutil
import uuid
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import psutil
from local_app.timeline import RemoteClock
from local_app.updates import Store, Updater, BUILD, write_json

ROOT=Path(__file__).resolve().parents[1]

class StartupCacheTests(unittest.TestCase):
    def setUp(self):
        self.directory=ROOT/'build/test/startup-cache-tests'/uuid.uuid4().hex
        self.store=Store(self.directory)
        self.app=SimpleNamespace(catalog=SimpleNamespace(data_sha='dataset',identity={'releaseId':'release'}))
    def tearDown(self):
        self.directory.resolve().relative_to((ROOT/'build/test/startup-cache-tests').resolve())
        shutil.rmtree(self.directory)
    def clock_record(self):
        clock=RemoteClock()
        clock.observe({'Date':'Fri, 04 Dec 2026 00:00:00 GMT'},BUILD,.1)
        return clock.snapshot()
    def recent(self):
        write_json(self.store.root/'clock.json',self.clock_record())
        record={'status':{'phase':'current'},'checkedMonotonic':time.monotonic()-20,
                'bootTime':psutil.boot_time(),'datasetId':'dataset','identity':{'releaseId':'release'}}
        write_json(self.store.root/'last-check.json',record)
        return record
    def test_clock_survives_restart_without_extending_its_expiry(self):
        # An exactly representable anchor makes the exact expiry boundary
        # independent of floating-point cancellation in the host uptime.
        with patch('local_app.timeline.time.monotonic',return_value=100.0):
            record=self.clock_record()
        clock=RemoteClock()
        with patch('local_app.timeline.time.monotonic',return_value=record['anchor']+300):
            self.assertTrue(clock.restore(record))
            self.assertEqual(clock.now(),record['epoch']+300000)
            self.assertEqual(clock.snapshot()['anchor'],record['anchor'])
        with patch('local_app.timeline.time.monotonic',return_value=record['anchor']+3600):
            self.assertIsNone(clock.now())
            self.assertFalse(RemoteClock().restore(record))
    def test_clock_rejects_reboot_future_anchor_and_corrupt_records(self):
        record=self.clock_record()
        for bad in ({}, {**record,'bootTime':record['bootTime']-100},
                    {**record,'anchor':time.monotonic()+100}, {**record,'epoch':float('nan')}):
            with self.subTest(record=bad):self.assertFalse(RemoteClock().restore(bad))
    def test_restart_reuses_success_but_manual_check_still_runs(self):
        self.recent()
        updater=Updater(self.app,self.store)
        with patch.object(updater,'check') as check:
            updater.start()
            check.assert_not_called()
            updater.stop.set()
        self.assertEqual(updater.state()['phase'],'current')
        self.assertAlmostEqual(updater.next_check-time.monotonic(),1780,delta=2)
        updater.stop.clear()
        with patch.object(updater,'run') as run,patch.object(updater,'refresh_clock'):
            updater.check();updater.thread.join(2)
            run.assert_called_once()
    def test_failed_old_or_different_catalog_checks_are_not_reused(self):
        original=self.recent()
        for change in ({'status':{'phase':'retained'}},{'checkedMonotonic':time.monotonic()-1801},
                       {'datasetId':'other'},{'identity':{'releaseId':'other'}},
                       {'bootTime':psutil.boot_time()-100}):
            write_json(self.store.root/'last-check.json',{**original,**change})
            self.assertFalse(Updater(self.app,self.store).reuse_recent_check())
    def test_clock_completes_while_version_check_is_blocked(self):
        entered=threading.Event();release=threading.Event()
        def transport(address,limit):
            self.assertTrue(address.startswith(BUILD+'?clock='))
            return b'{"format":"moenotes.music-data-build/1"}',{'Date':'Fri, 04 Dec 2026 00:00:00 GMT'},.1
        updater=Updater(self.app,self.store,transport=transport)
        def slow_check():
            entered.set();release.wait(5)
        try:
            with patch.object(updater,'run',side_effect=slow_check):
                updater.check()
                self.assertTrue(entered.wait(2))
                updater.clock_thread.join(2)
                self.assertIsNotNone(updater.clock.now())
                self.assertTrue(updater.thread.is_alive())
                self.assertEqual(updater.state()['phase'],'checking')
                self.assertTrue((self.store.root/'clock.json').is_file())
        finally:
            release.set();updater.thread.join(2);updater.stop.set()

if __name__=='__main__':unittest.main()
