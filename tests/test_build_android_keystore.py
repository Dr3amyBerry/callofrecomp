"""The APK signing key must never be regenerated silently or kept in the repo."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('build_android', ROOT / 'tools/recomp/build_android.py')
build_android = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_android)


class KeystoreTest(unittest.TestCase):
    def test_default_lives_outside_repository(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(build_android.KEYSTORE_ENV, None)
            key = build_android.default_keystore(ROOT)
        self.assertFalse(key.resolve().is_relative_to(ROOT.resolve()))
        self.assertEqual(key.parent.name, 'callofrecomp-backup-key')

    def test_environment_overrides_default(self):
        with mock.patch.dict(os.environ, {build_android.KEYSTORE_ENV: '/keys/cod.keystore'}):
            self.assertEqual(build_android.default_keystore(ROOT), Path('/keys/cod.keystore'))

    def test_missing_key_stops_without_creating_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / 'missing.keystore'
            with mock.patch.object(build_android, 'run') as run:
                with self.assertRaises(SystemExit) as stop:
                    build_android.ensure_keystore(key, ROOT, create=False)
            run.assert_not_called()
            self.assertFalse(key.exists())
            self.assertIn('cannot update installed copies', str(stop.exception))

    def test_app_knows_the_official_certificate(self):
        digest = build_android.official_certificate(ROOT)
        line = 'V3.0 Signer: certificate SHA-256 digest: ' + digest + '\n'
        self.assertEqual(build_android.signer_digest('Verifies\n' + line), digest)

    def test_native_side_expects_the_same_certificate(self):
        source = (ROOT / 'tools/recomp/runtime/package_info.h').read_text(encoding='utf-8')
        table = source.split('package_expected[32] = {')[1].split('}')[0]
        stored = [int(value, 16) for value in table.replace('\n', ' ').split(',')]
        digest = bytes(value ^ (0xA7 + 31 * i & 0xFF) for i, value in enumerate(stored)).hex()
        self.assertEqual(digest, build_android.official_certificate(ROOT))

    def test_key_inside_repository_is_refused(self):
        with self.assertRaises(SystemExit) as stop:
            build_android.ensure_keystore(ROOT / 'build-android-package/debug.keystore', ROOT, create=False)
        self.assertIn('outside the repository', str(stop.exception))

    def test_new_keystore_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / 'existing.keystore'
            key.write_bytes(b'key')
            with self.assertRaises(SystemExit):
                build_android.ensure_keystore(key, ROOT, create=True)
            self.assertEqual(key.read_bytes(), b'key')
            self.assertEqual(build_android.ensure_keystore(key, ROOT, create=False), key.resolve())


if __name__ == '__main__':
    unittest.main()
