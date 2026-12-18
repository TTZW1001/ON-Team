import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError

from local_app.updates import Updater


class UpdateCooldownTests(unittest.TestCase):
    def test_rate_limit_survives_manual_click_and_restart(self):
        with tempfile.TemporaryDirectory() as root:
            store = SimpleNamespace(root=Path(root), recovery=None)
            app = SimpleNamespace(catalog=SimpleNamespace(manifest={}, data_sha='test', identity={}))
            error = HTTPError('https://api.github.com/repos/example', 403, 'rate limit exceeded',
                              {'Retry-After': '180'}, None)
            transport = Mock(side_effect=error)
            updater = Updater(app, store, transport)
            updater.run()
            # The initial check also uses a separate clock source.
            transport.reset_mock()
            self.assertEqual(updater.state()['updateKind'], 'rate-limited')
            self.assertEqual(updater.state()['retryAfterSeconds'], 180)
            self.assertEqual(updater.check()['phase'], 'retained')
            restarted = Updater(app, store, transport)
            self.assertTrue(restarted.reuse_recent_check())
            self.assertEqual(restarted.check()['updateKind'], 'rate-limited')
            transport.assert_not_called()
