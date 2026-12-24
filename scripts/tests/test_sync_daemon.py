from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import sync_daemon as daemon


class DaemonTest(unittest.TestCase):
    def test_build_only_when_inputs_change_and_retry_failed_build(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in daemon.REQUIRED_PAGES:
                (root / name).touch()
            stamp = root / "stamp"
            stamp.write_bytes(b"previous")
            with patch.multiple(daemon, SITE=root, PUBLISHED=stamp), \
                 patch.object(daemon, "input_digest", return_value=b"current"), \
                 patch.object(daemon, "build", side_effect=[RuntimeError("build failed"), None]) as build, \
                 patch.object(daemon, "save", side_effect=lambda path, data: path.write_bytes(data)):
                with self.assertRaises(RuntimeError):
                    daemon.publish_if_changed()
                self.assertEqual(stamp.read_bytes(), b"previous")
                daemon.publish_if_changed()
                daemon.publish_if_changed()
                self.assertEqual(build.call_count, 2)
                self.assertEqual(stamp.read_bytes(), b"current")

    def test_waits_after_each_round_and_recovers_without_repeating_full_rescan(self):
        with TemporaryDirectory() as directory:
            stop = Mock()
            stop.is_set.side_effect = [False, False, False, False, True]
            options = SimpleNamespace(album="Fixture", full_rescan=True, cookie_directory=None, username=None)
            with patch.object(daemon, "TMP", Path(directory)), \
                 patch.object(daemon, "sync") as sync, \
                 patch.object(daemon, "publish_if_changed", side_effect=[RuntimeError("build failed"), None]), \
                 self.assertLogs(level="ERROR"):
                daemon.daemon_loop(options, stop)
            self.assertEqual([call.args[1] for call in sync.call_args_list], [True, False])
            self.assertEqual([call.args[0] for call in stop.wait.call_args_list], [30, 30])
