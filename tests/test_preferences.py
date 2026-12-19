import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from dotport import ConfigError, ConfigStore, preferences


class PreferencesTests(unittest.TestCase):
    def test_private_root_scoped_preferences_and_corruption(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            store = ConfigStore(root)
            self.assertEqual(preferences.load(store), ({"confirm_discard": True}, None))
            self.assertEqual(list(root.iterdir()), [])
            with self.assertRaises(ConfigError):
                preferences.save(store, {"confirm_discard": 1})
            preferences.save(store, {"confirm_discard": False})
            self.assertEqual(preferences.load(store), ({"confirm_discard": False}, None))
            state = root / ".dotport"
            self.assertEqual(state.stat().st_mode & 0o777, 0o700)
            config = state / "config.json"
            self.assertEqual(config.stat().st_mode & 0o777, 0o600)
            config.write_text("corrupt")
            self.assertTrue(preferences.load(store)[1])
            preferences.save(store, {"confirm_discard": True})
            os.symlink(config, root / ".aliases")
            self.assertEqual(store.status(".aliases"), "unsupported")
            with self.assertRaises(ConfigError):
                store.read(".dotport/config.json")
