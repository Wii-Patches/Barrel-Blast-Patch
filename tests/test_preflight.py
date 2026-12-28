"""The checks made before patching, without game data and without a full drive."""

from collections import namedtuple
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import gui
import preflight

Usage = namedtuple("Usage", "total used free")
GB = preflight.GB


def sized(path, size):
    """a file that says it is `size` bytes long and takes no room"""
    with open(path, "wb") as f:
        f.truncate(size)
    return str(path)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.work = self.dir / "work"
        self.work.mkdir()

    def refuses(self, free, *args, **kwargs):
        with patch.object(preflight.shutil, "disk_usage", return_value=Usage(0, 0, int(free * GB))):
            try:
                preflight.check_space(*args, **kwargs)
            except RuntimeError as e:
                return str(e)
        return None

    def test_types(self):
        image = self.dir / "game.iso"
        for head, said in ((b"RVZ\x01", "Dolphin"), (b"MZ\x90", "program"), (b"PK\x03\x04", "Unpack")):
            image.write_bytes(head + bytes(64))
            with self.assertRaisesRegex(RuntimeError, said):
                preflight.check_type(str(image))
        wii = b"MZZE01" + bytes(18) + bytes.fromhex("5d1c9ea3") + bytes(64)  # an ID is never taken for a program
        for data in (b"WBFS" + bytes(64), b"WIA\x01" + bytes(64), wii, b"short", b""):
            image.write_bytes(data)
            preflight.check_type(str(image))
        preflight.check_type(str(self.dir / "missing.iso"))

    def test_wbfs_space(self):
        image = sized(self.dir / "game.wbfs", 2 * GB)  # extracted 2 + rebuilt 2 + backup 2 + margin 0.5
        self.assertIn("needs about 6.5 GB", self.refuses(6.4, image, self.work))
        self.assertIsNone(self.refuses(6.5, image, self.work))
        sized(image + ".bak", 1)  # no second backup is made
        self.assertIsNone(self.refuses(4.5, image, self.work))
        self.assertIsNotNone(self.refuses(4.4, image, self.work))

    def test_iso_is_checked_again_once_extracted(self):
        image = sized(self.dir / "game.iso", 4 * GB)
        self.assertIn("at least 8.5 GB", self.refuses(8.4, image, self.work))
        self.assertIsNone(self.refuses(8.5, image, self.work))
        fst = self.work / "fst"
        fst.mkdir()
        sized(fst / "data", 3 * GB)
        said = self.refuses(7, image, self.work, str(fst))
        self.assertIn("about 11.5 GB free there, and 10.0 GB is free", said)
        self.assertIsNone(self.refuses(8.5, image, self.work, str(fst)))

    def test_other_ways_of_writing(self):
        image = sized(self.dir / "game.wbfs", 2 * GB)
        self.assertIsNone(self.refuses(4.5, image, self.work, backup="rename"))
        self.assertIsNone(self.refuses(4.5, image, self.work, out=str(self.dir / "new.wbfs")))
        self.assertIsNotNone(self.refuses(6.4, image, self.work, staged=False))
        self.assertIsNotNone(self.refuses(6.8, image, self.work, out=str(self.dir / "new.iso")))  # 2 + a whole disc

    def test_two_drives(self):
        image = sized(self.dir / "game.wbfs", 2 * GB)
        places = {os.path.abspath(self.dir): 2.5, "/system": 4.5}
        real = os.stat

        def stat(path, *args, **kwargs):
            return Mock(st_dev=99) if path == "/system" else real(path, *args, **kwargs)

        def usage(path):
            return Usage(0, 0, int(places[path] * GB))

        with patch.object(preflight.os, "stat", stat), patch.object(preflight.shutil, "disk_usage", usage):
            with patch.object(preflight.os.path, "abspath", lambda p: str(p)):
                preflight.check_space(image, "/system/work")
                for place in places:
                    places[place] -= 0.1
                    with self.assertRaises(RuntimeError):
                        preflight.check_space(image, "/system/work")
                    places[place] += 0.1

    def test_a_drive_that_does_not_say(self):
        image = sized(self.dir / "game.wbfs", 2 * GB)
        with patch.object(preflight.shutil, "disk_usage", side_effect=OSError):
            preflight.check_space(image, self.work)
        preflight.check_space(str(self.dir / "missing.wbfs"), self.work)

    def test_stops_before_wit_runs(self):
        for name, data, free, said in (
            ("game.rvz", b"RVZ\x01", 99, "Dolphin"),
            ("game.wbfs", b"WBFS", 0.1, "Not enough free space"),
        ):
            image = self.dir / name
            image.write_bytes(data + bytes(64))
            done = Mock()
            with (
                patch.object(gui, "find_wit", return_value="wit"),
                patch.object(gui.subprocess, "run") as wit,
                patch.object(preflight.shutil, "disk_usage", return_value=Usage(0, 0, int(free * GB))),
            ):
                gui.run_patch(str(image), "autopoll", Mock(), done)
            wit.assert_not_called()
            self.assertFalse(done.call_args.args[0])
            self.assertIn(said, done.call_args.args[1])
            self.assertEqual(sorted(p.name for p in self.dir.iterdir()), sorted([name, "work"]))
            image.unlink()


if __name__ == "__main__":
    unittest.main()
