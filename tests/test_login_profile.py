import hashlib
import io
import unittest
import zipfile
from unittest.mock import patch

import install_component as component
from adapters.otonote import InputError


class ProfileTests(unittest.TestCase):
    def test_only_expected_member_is_read(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('ournotes-growth-source/sdk.bhk.xml', b'profile')
            archive.writestr('../other.py', b'ignored')
        digest = hashlib.sha256(stream.getvalue()).hexdigest()
        stream.seek(0)
        with patch.object(component, 'PROFILE_SHA', digest), patch.object(component.urllib.request, 'build_opener') as opener:
            opener.return_value.open.return_value = stream
            self.assertEqual(component.fetch_profile(), b'profile')

    def test_reject_bad_hash_before_unzip(self):
        with patch.object(component.urllib.request, 'build_opener') as opener:
            opener.return_value.open.return_value = io.BytesIO(b'changed')
            with self.assertRaisesRegex(InputError, '完整性'):
                component.fetch_profile()

    def test_reject_untrusted_redirects(self):
        for url in ('http://release-assets.githubusercontent.com/a', 'https://example.com/a'):
            with self.assertRaises(InputError):
                component.ReleaseRedirect().redirect_request(None, None, 302, '', {}, url)

    def test_network_failure_is_actionable(self):
        with patch.object(component.urllib.request, 'build_opener') as opener:
            opener.return_value.open.side_effect = TimeoutError()
            with self.assertRaisesRegex(InputError, 'GitHub'):
                component.fetch_profile()

    def test_existing_profile_is_never_replaced_by_automatic_setup(self):
        import os
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, LOCALAPPDATA=folder):
            profile = Path(folder)/'ON-Team-Components/sdk.xml'
            profile.parent.mkdir()
            profile.write_bytes(b'existing')
            with patch.object(component, 'fetch_profile') as fetch, patch.object(component, 'checked_runtime', return_value='python.exe'), patch.object(component.subprocess, 'run') as run:
                run.return_value.returncode = 0
                run.return_value.stdout = b'{"type":"authProbe"}'
                component.configure({'automatic': True}, Path(folder))
                fetch.assert_not_called()
                self.assertEqual(profile.read_bytes(), b'existing')

    def test_bad_probe_does_not_publish(self):
        import os
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, LOCALAPPDATA=folder):
            with patch.object(component, 'fetch_profile', return_value=b'invalid'), patch.object(component, 'checked_runtime', return_value='python.exe'), patch.object(component.subprocess, 'run') as run:
                run.return_value.returncode = 1
                with self.assertRaises(InputError):
                    component.configure({'automatic': True}, Path(folder))
                self.assertFalse((Path(folder)/'ON-Team-Components/sdk.xml').exists())
