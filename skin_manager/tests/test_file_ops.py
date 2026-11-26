import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skin_manager import file_ops


class BuildCopyTests(unittest.TestCase):
    def test_copy_has_independent_inode_content_and_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            source, destination = Path(temp) / "source", Path(temp) / "destination"
            source.write_bytes(b"original data")
            os.utime(source, ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))
            file_ops.copy_build_file(source, destination)
            self.assertEqual(destination.read_bytes(), source.read_bytes())
            self.assertNotEqual(destination.stat().st_ino, source.stat().st_ino)
            self.assertEqual(destination.stat().st_mtime_ns, source.stat().st_mtime_ns)
            destination.write_bytes(b"edited output")
            self.assertEqual(source.read_bytes(), b"original data")

    def test_unavailable_or_failed_clone_falls_back(self):
        for clone in (None, lambda *args: -1):
            with self.subTest(clone=clone), tempfile.TemporaryDirectory() as temp:
                source, destination = Path(temp) / "source", Path(temp) / "destination"
                source.write_bytes(b"portable data")
                with patch.object(file_ops, "_clonefile", clone):
                    file_ops.copy_build_file(source, destination)
                self.assertEqual(destination.read_bytes(), b"portable data")

    def test_existing_destination_keeps_layer_overwrite_behavior(self):
        with tempfile.TemporaryDirectory() as temp:
            source, destination = Path(temp) / "source", Path(temp) / "destination"
            source.write_bytes(b"later layer")
            destination.write_bytes(b"earlier layer")
            with patch.object(file_ops, "_clonefile") as clone:
                file_ops.copy_build_file(source, destination)
                clone.assert_not_called()
            self.assertEqual(destination.read_bytes(), b"later layer")

    def test_regular_copy_mode_only_disables_cloning_inside_context(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            source.write_bytes(b"original data")
            with patch.object(file_ops, "_clonefile", return_value=-1) as clone:
                with file_ops.regular_build_copies():
                    file_ops.copy_build_file(source, root / "regular")
                    clone.assert_not_called()
                file_ops.copy_build_file(source, root / "after")
                clone.assert_called_once()

    def test_symlink_semantics_use_portable_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "source").write_bytes(b"linked data")
            (root / "link").symlink_to(root / "source")
            with patch.object(file_ops, "_clonefile") as clone:
                file_ops.copy_build_file(root / "link", root / "followed")
                file_ops.copy_build_file(root / "link", root / "retained", follow_symlinks=False)
                clone.assert_not_called()
            self.assertFalse((root / "followed").is_symlink())
            self.assertEqual((root / "followed").read_bytes(), b"linked data")
            self.assertTrue((root / "retained").is_symlink())


if __name__ == "__main__":
    unittest.main()
