"""Real POSIX/Linux symlink, hardlink, and dir_fd TOCTOU tests for path_safety.

Uses only Python stdlib (`unittest`) so this suite runs both under backend
pytest AND natively inside Linux/WSL2 (`/usr/bin/python3 -m unittest`) with
zero external dependencies.
"""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
_PATH_SAFETY_FILE = BACKEND_DIR / "app" / "agents" / "path_safety.py"
_SPEC = importlib.util.spec_from_file_location("app.agents.path_safety", _PATH_SAFETY_FILE)
assert _SPEC is not None and _SPEC.loader is not None
path_safety = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(path_safety)


class TestPathSafetyCrossPlatform(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self.sibling = self.root / "ws_evil"
        self.sibling.mkdir()
        self.external_file = self.sibling / "secret.txt"
        self.external_file.write_text("EXTERNAL_SECRET", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _require_os_symlinks(self):
        probe = self.root / "_symlink_probe"
        try:
            probe.symlink_to(self.external_file)
            probe.unlink()
        except (OSError, NotImplementedError):
            self.skipTest("OS/filesystem denies unprivileged symlink creation.")

    def test_valid_nested_create_modify_delete(self):
        path_safety.safe_write_bytes(self.ws, "nested/dir/mod.txt", b"hello\n")
        self.assertEqual(
            path_safety.safe_read_bytes(self.ws, "nested/dir/mod.txt"), b"hello\n"
        )
        path_safety.safe_modify_text(
            self.ws, "nested/dir/mod.txt", lambda s: s.replace("hello", "world")
        )
        self.assertEqual(
            path_safety.safe_read_bytes(self.ws, "nested/dir/mod.txt"), b"world\n"
        )
        self.assertTrue(path_safety.safe_delete_file(self.ws, "nested/dir/mod.txt"))
        self.assertFalse((self.ws / "nested" / "dir" / "mod.txt").exists())

    def test_sibling_prefix_and_root_and_windows_paths_rejected(self):
        for bad in [
            "../ws_evil/secret.txt",
            "a/../../ws_evil/secret.txt",
            ".",
            "./",
            "",
            "C:\\Windows\\win.ini",
            "D:/secret.txt",
            "C:drive_rel.txt",
            "\\\\server\\share\\x.py",
            "//server/share/x.py",
            "/etc/passwd",
        ]:
            with self.assertRaises(PermissionError, msg=f"Should reject {bad!r}"):
                path_safety.resolve_safe_workspace_target(self.ws, bad)
        self.assertEqual(self.external_file.read_text(encoding="utf-8"), "EXTERNAL_SECRET")

    def test_real_os_symlinks_external_internal_parent_and_broken_rejected(self):
        self._require_os_symlinks()

        # Internal target
        internal = self.ws / "real.txt"
        internal.write_text("REAL_INTERNAL", encoding="utf-8")

        # 8. Direct external symlink
        ext_link = self.ws / "ext_link.txt"
        ext_link.symlink_to(self.external_file)
        with self.assertRaises(PermissionError):
            path_safety.resolve_safe_workspace_target(self.ws, "ext_link.txt")
        with self.assertRaises(PermissionError):
            path_safety.safe_write_bytes(self.ws, "ext_link.txt", b"OVERWRITE")
        with self.assertRaises(PermissionError):
            path_safety.safe_delete_file(self.ws, "ext_link.txt")

        # 9. Direct internal symlink
        int_link = self.ws / "int_link.txt"
        int_link.symlink_to(internal)
        with self.assertRaises(PermissionError):
            path_safety.resolve_safe_workspace_target(self.ws, "int_link.txt")

        # 10. Symlinked parent directory
        parent_link = self.ws / "linked_parent"
        parent_link.symlink_to(self.sibling, target_is_directory=True)
        with self.assertRaises(PermissionError):
            path_safety.resolve_safe_workspace_target(self.ws, "linked_parent/secret.txt")
        with self.assertRaises(PermissionError):
            path_safety.safe_write_bytes(self.ws, "linked_parent/new.txt", b"X")

        # 11. Broken symlink
        broken = self.ws / "broken_link.txt"
        broken.symlink_to(self.sibling / "does_not_exist_anywhere.txt")
        with self.assertRaises(PermissionError):
            path_safety.resolve_safe_workspace_target(self.ws, "broken_link.txt")
        with self.assertRaises(PermissionError):
            path_safety.safe_write_bytes(self.ws, "broken_link.txt", b"X")

        self.assertEqual(self.external_file.read_text(encoding="utf-8"), "EXTERNAL_SECRET")
        self.assertEqual(internal.read_text(encoding="utf-8"), "REAL_INTERNAL")

    def test_real_posix_dir_fd_toctou_race_blocked(self):
        self._require_os_symlinks()
        if not path_safety.supports_posix_dir_fd():
            self.skipTest("POSIX dir_fd + O_NOFOLLOW is only active on POSIX hosts.")

        target_rel = "sub/target.txt"
        path_safety.safe_write_bytes(self.ws, target_rel, b"original\n")

        # Swap 'target.txt' with an external symlink right inside safe_modify_text's transform_fn
        # (after resolve_safe_workspace_target and read fd have already completed!)
        target_path = self.ws / "sub" / "target.txt"

        def race_transform(orig: str) -> str:
            target_path.unlink()
            target_path.symlink_to(self.external_file)
            return orig + "raced\n"

        with self.assertRaises(PermissionError):
            path_safety.safe_modify_text(self.ws, target_rel, race_transform)

        self.assertEqual(self.external_file.read_text(encoding="utf-8"), "EXTERNAL_SECRET")

    def test_real_posix_parent_swap_after_validation_blocked_by_open_dir_fd(self):
        self._require_os_symlinks()
        if not path_safety.supports_posix_dir_fd():
            self.skipTest("POSIX dir_fd + O_NOFOLLOW is only active on POSIX hosts.")

        sub_dir = self.ws / "pkg"
        sub_dir.mkdir()
        (sub_dir / "file.txt").write_text("v1\n", encoding="utf-8")

        # Hook resolve_safe_workspace_target to swap 'pkg' -> symlink right AFTER lexical/lstat check
        real_resolve = path_safety.resolve_safe_workspace_target

        def race_resolve(*args, **kwargs):
            res = real_resolve(*args, **kwargs)
            for item in sub_dir.iterdir():
                item.unlink()
            sub_dir.rmdir()
            sub_dir.symlink_to(self.sibling, target_is_directory=True)
            return res

        with patch.object(path_safety, "resolve_safe_workspace_target", side_effect=race_resolve):
            with self.assertRaises(PermissionError):
                path_safety.safe_write_bytes(self.ws, "pkg/secret.txt", b"PWNED")

        self.assertEqual(self.external_file.read_text(encoding="utf-8"), "EXTERNAL_SECRET")

    def test_hardlink_blocked(self):
        f = self.ws / "orig.txt"
        f.write_text("SAFE", encoding="utf-8")
        alias = self.sibling / "hard_alias.txt"
        try:
            os.link(str(f), str(alias))
        except (OSError, NotImplementedError):
            self.skipTest("Hard links not supported on this filesystem.")

        with self.assertRaises(PermissionError):
            path_safety.resolve_safe_workspace_target(self.ws, "orig.txt")
        with self.assertRaises(PermissionError):
            path_safety.safe_write_bytes(self.ws, "orig.txt", b"X")
        with self.assertRaises(PermissionError):
            path_safety.safe_delete_file(self.ws, "orig.txt")
        self.assertEqual(alias.read_text(encoding="utf-8"), "SAFE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
