"""A public-source refusal must not disable independently verified cached play."""
import io
import json
import shutil
import unittest
import urllib.error
import uuid
import threading
from pathlib import Path
from types import SimpleNamespace

from local_app.updates import BUILD, CLIENT, IDENTITY, Store, Updater
from local_app.public_builder import COMMITS

ROOT = Path(__file__).resolve().parents[1]


class UnpublishedUpdateTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / 'build/test/p8-update-diagnosis/tests' / uuid.uuid4().hex
        self.store = Store(self.root)
        self.pointer = b'{"bundle":"saved-test-bundle","datasetId":"saved-test-data"}'
        (self.root / 'active.json').write_bytes(self.pointer)
        self.report = {'personal': 'unchanged'}
        self.app = SimpleNamespace(catalog=SimpleNamespace(manifest={'producer': 'ournotes-public-projection/1'},
                                                         data_sha='saved-test-data',identity={'releaseId':'saved'}),
                                   report=self.report,gate=threading.Lock())

    def tearDown(self):
        self.root.resolve().relative_to((ROOT / 'build/test').resolve())
        shutil.rmtree(self.root)

    def exercise(self, *, identity_age=600, build_age=0, body=b'{"error":{"code":"content_unpublished"}}'):
        self.calls = []
        identity = {'schema': 'haneoka-resource-release-identity-v1', 'server': 'intl',
                    'releaseId': 'r-' + 'a' * 20, 'sourceId': 'test-source'}

        def transport(address, maximum):
            self.calls.append(address)
            headers = {'Date': 'Wed, 11 Nov 2026 13:30:00 GMT'}
            if address == IDENTITY:
                return json.dumps(identity).encode(), dict(headers, Age=str(identity_age)), .1
            if address == COMMITS:
                return json.dumps([{'sha':'a'*40}]).encode(),headers,.1
            if address.startswith('https://haneoka.org/api/v1/team-builder/intl?release='):
                raise urllib.error.HTTPError(address, 403, 'Forbidden', {}, io.BytesIO(body))
            if address.startswith(BUILD + '?clock='):
                return b'{"format":"moenotes.music-data-build/1"}', dict(headers, Age=str(build_age)), .1
            self.fail('Denied files must not trigger alternate paths or further content downloads: ' + address)

        updater = Updater(self.app, self.store, transport)
        updater.run()
        self.assertEqual((self.root / 'active.json').read_bytes(), self.pointer)
        self.assertEqual(self.app.report, self.report)
        self.assertEqual(self.calls.count(CLIENT), 0)
        self.assertFalse(list(self.root.glob('staging-*')))
        return updater

    def test_refusal_keeps_saved_data_and_independent_https_clock(self):
        updater = self.exercise()
        self.assertEqual(updater.state()['updateKind'], 'content-unpublished')
        self.assertIn('未公开', updater.state()['message'])
        self.assertTrue(updater.clock.state()['verified'])
        self.assertTrue(updater.clock.source.startswith(BUILD + '?clock='))
        self.assertEqual(sum(u.startswith(BUILD + '?clock=') for u in self.calls), 1)

    def test_fresh_identity_clock_does_not_need_a_fallback(self):
        updater = self.exercise(identity_age=0)
        self.assertTrue(updater.clock.state()['verified'])
        self.assertEqual(updater.clock.source, IDENTITY)
        self.assertFalse(any(u.startswith(BUILD) for u in self.calls))

    def test_stale_clock_stays_unknown_instead_of_using_local_time(self):
        updater = self.exercise(build_age=600)
        self.assertFalse(updater.clock.state()['verified'])
        self.assertEqual(updater.clock.classify(0, 2**53), 'unknown')
        self.assertEqual(updater.state()['updateKind'], 'content-unpublished')

    def test_unrelated_forbidden_response_is_not_mislabelled(self):
        updater = self.exercise(body=b'<html>Forbidden</html>')
        self.assertEqual(updater.state()['updateKind'], 'check-failed')


if __name__ == '__main__':
    unittest.main()
