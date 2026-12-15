"""Tests for resolve_hub_pickup_dir — prevents Windows drive-letter paths from creating bogus 'G:' dirs on WSL/POSIX."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

INGEST_DIR = Path(__file__).resolve().parent.parent
if str(INGEST_DIR) not in sys.path:
    sys.path.insert(0, str(INGEST_DIR))

import server  # noqa: E402


class TestResolveHubPickupDir(unittest.TestCase):
    def test_rejects_windows_drive_letter_on_posix_and_falls_back_to_canonical_hub(self):
        if os.name == "nt":
            self.skipTest("POSIX/WSL-specific foreign-OS path rejection test")
        fake_hub = Path("/tmp/fake_dd_hub")
        with mock.patch.object(server, "get_dd_hub_root", return_value=fake_hub):
            for bad in [
                "G:/My Drive/dd_hub/audio",
                r"G:\My Drive\dd_hub\audio",
                r"\\server\share\dd_hub\audio",
                "/path/to/dd_hub/audio",
                "relative/audio",
                "",
            ]:
                got = server.resolve_hub_pickup_dir(custom_dest=bad, subdir="audio", settings={"gdrive_pickup_path": bad})
                self.assertEqual(got, fake_hub / "audio", f"bad={bad!r} resolved to {got!r}")

            got_vid = server.resolve_hub_pickup_dir(
                custom_dest=r"G:\My Drive\dd_hub\video",
                subdir="video",
                settings={"gdrive_video_pickup_path": r"G:\My Drive\dd_hub\video"},
            )
            self.assertEqual(got_vid, fake_hub / "video")

    def test_accepts_valid_native_absolute_override(self):
        if os.name == "nt":
            self.skipTest("POSIX/WSL-specific absolute path test")
        fake_hub = Path("/tmp/fake_dd_hub")
        custom = "/tmp/custom_pickup_audio"
        with mock.patch.object(server, "get_dd_hub_root", return_value=fake_hub):
            got = server.resolve_hub_pickup_dir(custom_dest=custom, subdir="audio", settings={})
            self.assertEqual(got, Path(custom))


if __name__ == "__main__":
    unittest.main()
