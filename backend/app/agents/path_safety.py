"""Cross-platform path containment, symlink/junction rejection, and TOCTOU-safe I/O.

Used uniformly by PatchValidator, CodeExecutorAgent, and RollbackManager so
every validation, snapshot, patch application, deletion, and rollback step
enforces identical fail-closed containment rules on both Linux and Windows.

POSIX TOCTOU properties:
- Uses descriptor-relative traversal (`O_DIRECTORY | O_NOFOLLOW` + `dir_fd`)
  from the trusted workspace root directory to pin parent directories by inode.
- Uses `O_NOFOLLOW` + `os.fstat()` regular-file/link-count/inode checks on leaf
  reads, creates, modifies, and `dir_fd` unlinks.

Windows limitations:
- Windows C runtime / Python `os.open` does not implement POSIX `dir_fd` or
  `O_NOFOLLOW`. On Windows this module performs immediate pre-open `os.lstat()`
  (catching symlinks and `FILE_ATTRIBUTE_REPARSE_POINT` junctions) across every
  path component plus post-open `os.fstat()` `(st_dev, st_ino, st_nlink)`
  verification before truncation/writes. A small user-space window remains
  between `lstat` and Win32 `open`/`unlink` on Windows.
"""

import errno
import os
import re
import stat
from pathlib import Path
from typing import Callable, List, Optional, Tuple, Type

_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)


def supports_posix_dir_fd() -> bool:
    """Return True when the OS supports POSIX dir_fd + O_NOFOLLOW + O_DIRECTORY."""
    return (
        os.name == "posix"
        and hasattr(os, "O_NOFOLLOW")
        and hasattr(os, "O_DIRECTORY")
        and os.open in os.supports_dir_fd
        and os.unlink in os.supports_dir_fd
        and os.stat in os.supports_dir_fd
    )


def is_symlink_or_reparse_point(path: Path) -> bool:
    """Return True if *path* is a symlink, broken symlink, or Windows reparse point."""
    try:
        st = os.lstat(path)
    except OSError:
        return False

    if stat.S_ISLNK(st.st_mode):
        return True

    if os.name == "nt":
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400):
            return True

    return False


def assert_not_hardlinked(
    path: Path,
    display_path: str,
    *,
    error_cls: Type[Exception] = PermissionError,
) -> os.stat_result:
    """Verify via lstat that *path* is a single-link regular file (not symlink/hardlink)."""
    if is_symlink_or_reparse_point(path):
        raise error_cls(f"Symlink detected at target path '{display_path}'.")
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or (
        os.name == "nt"
        and (getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400))
    ):
        raise error_cls(f"Symlink detected at target path '{display_path}'.")
    if stat.S_ISDIR(st.st_mode):
        raise error_cls(f"Target path '{display_path}' is a directory, expected a file.")
    nlink = getattr(st, "st_nlink", 1)
    if nlink > 1:
        raise error_cls(
            f"Hard link detected on target '{display_path}' (links: {nlink}). Write blocked."
        )
    return st


def normalize_relative_target(
    raw_target: str,
    *,
    error_cls: Type[Exception] = PermissionError,
) -> Tuple[str, Tuple[str, ...]]:
    """Validate and normalize a workspace-relative file path on Linux and Windows.

    Rejects empty values, null bytes, newlines, POSIX absolute paths, UNC paths,
    Windows device paths, Windows drive-letter prefixes (even on Linux), ``..``
    traversal segments, trailing directory slashes, and workspace-root ``.``.
    """
    if not isinstance(raw_target, str) or not raw_target.strip():
        raise error_cls("target_file is empty.")

    if raw_target != raw_target.strip():
        raise error_cls(
            f"Illegal leading or trailing whitespace in target path: '{raw_target}'."
        )

    cleaned = raw_target

    if "\x00" in cleaned or "\r" in cleaned or "\n" in cleaned:
        raise error_cls(f"Illegal control character in target path: '{raw_target}'.")

    # Reject absolute, UNC, device, or drive-letter paths uniformly across OSes
    if cleaned.startswith("/") or cleaned.startswith("\\"):
        raise error_cls(
            f"Absolute or UNC path rejected: '{cleaned}'. "
            "target_file must be a relative path within the workspace."
        )
    if _DRIVE_PREFIX_RE.match(cleaned) or Path(cleaned).is_absolute():
        raise error_cls(
            f"Absolute or drive-letter path rejected: '{cleaned}'. "
            "target_file must be a relative path within the workspace."
        )

    if cleaned.endswith("/") or cleaned.endswith("\\"):
        raise error_cls(f"Directory path cannot be a file target: '{cleaned}'.")

    raw_segments = re.split(r"[/\\]+", cleaned)
    clean_parts: List[str] = []
    for seg in raw_segments:
        if not seg or seg == ".":
            continue
        if seg == "..":
            raise error_cls(
                f"Path traversal sequence detected in target_file: '{raw_target}'."
            )
        if ":" in seg:
            raise error_cls(
                f"Illegal colon / alternate data stream syntax in target_file: '{raw_target}'."
            )
        if seg.endswith(".") or seg.endswith(" "):
            raise error_cls(
                f"Illegal trailing dot or whitespace in path component '{seg}' of '{raw_target}'."
            )
        clean_parts.append(seg)

    if not clean_parts:
        raise error_cls(
            f"Workspace root modification is not permitted: '{raw_target}'."
        )

    return "/".join(clean_parts), tuple(clean_parts)


def resolve_safe_workspace_target(
    workspace_root: Path,
    raw_target: str,
    *,
    check_existing_hardlink: bool = True,
    error_cls: Type[Exception] = PermissionError,
) -> Path:
    """Validate *raw_target* against *workspace_root* without following symlinks/junctions.

    Under the fail-closed policy, ALL symlinks (direct, parent, broken, internal,
    or external) and Windows NTFS junctions/reparse points inside the workspace
    are rejected.
    """
    if not workspace_root.exists() or not workspace_root.is_dir():
        raise error_cls(f"Workspace root does not exist or is not a directory: '{workspace_root}'.")

    if is_symlink_or_reparse_point(workspace_root):
        raise error_cls(
            f"Symlink or reparse point rejected at workspace root '{workspace_root}'."
        )

    _, clean_parts = normalize_relative_target(raw_target, error_cls=error_cls)
    ws_resolved = workspace_root.resolve()

    # Walk un-resolved components relative to raw workspace_root AND resolved root
    raw_cursor = workspace_root
    res_cursor = ws_resolved
    for idx, part in enumerate(clean_parts):
        raw_cursor = raw_cursor / part
        res_cursor = res_cursor / part
        if is_symlink_or_reparse_point(raw_cursor) or is_symlink_or_reparse_point(res_cursor):
            kind = "target" if idx == len(clean_parts) - 1 else "ancestor directory"
            raise error_cls(
                f"Symlink detected in {kind} path '{raw_target}' at '{part}'."
            )
        # Ensure intermediate existing components are actual directories
        if idx < len(clean_parts) - 1 and os.path.lexists(raw_cursor):
            if not raw_cursor.is_dir():
                raise error_cls(
                    f"Path component '{part}' in '{raw_target}' is not a directory."
                )

    candidate = (ws_resolved / Path(*clean_parts)).resolve(strict=False)

    # Canonical Path.relative_to() check eliminates sibling-prefix & OS-separator bugs
    try:
        rel = candidate.relative_to(ws_resolved)
    except ValueError as exc:
        raise error_cls(
            f"Path escape detected: resolved path '{candidate}' is outside workspace '{ws_resolved}'."
        ) from exc

    if candidate == ws_resolved or not rel.parts:
        raise error_cls(
            f"Workspace root modification is not permitted: '{raw_target}'."
        )

    if check_existing_hardlink and os.path.lexists(candidate):
        assert_not_hardlinked(candidate, raw_target, error_cls=error_cls)

    return candidate


# ---------------------------------------------------------------------------
# Descriptor-relative TOCTOU-resistant file operations
# ---------------------------------------------------------------------------


def _map_posix_open_error(
    exc: OSError,
    rel_path: str,
    error_cls: Type[Exception],
) -> Exception:
    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
        return error_cls(
            f"Symlink or non-directory component blocked during operation on '{rel_path}'."
        )
    return exc


def _open_parent_dir_fd_posix(
    workspace_root: Path,
    clean_parts: Tuple[str, ...],
    *,
    create_parents: bool,
    error_cls: Type[Exception],
) -> Tuple[int, str]:
    """Open parent directory descriptor safely via O_DIRECTORY | O_NOFOLLOW."""
    if is_symlink_or_reparse_point(workspace_root):
        raise error_cls(f"Symlink rejected at workspace root '{workspace_root}'.")

    ws_resolved = workspace_root.resolve()
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | _O_CLOEXEC
    try:
        cur_fd = os.open(str(ws_resolved), dir_flags)
    except OSError as exc:
        raise _map_posix_open_error(exc, str(workspace_root), error_cls) from exc

    try:
        root_st = os.fstat(cur_fd)
        if not stat.S_ISDIR(root_st.st_mode):
            raise error_cls(f"Workspace root '{workspace_root}' is not a directory.")

        for part in clean_parts[:-1]:
            try:
                next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
            except FileNotFoundError:
                if not create_parents:
                    raise
                try:
                    os.mkdir(part, 0o755, dir_fd=cur_fd)
                except FileExistsError:
                    pass
                try:
                    next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                except OSError as exc:
                    raise _map_posix_open_error(exc, part, error_cls) from exc
            except OSError as exc:
                raise _map_posix_open_error(exc, part, error_cls) from exc

            os.close(cur_fd)
            cur_fd = next_fd

        return cur_fd, clean_parts[-1]
    except Exception:
        os.close(cur_fd)
        raise


def _check_regular_single_link_fstat(
    fd: int,
    display_path: str,
    error_cls: Type[Exception],
) -> os.stat_result:
    st = os.fstat(fd)
    if stat.S_ISDIR(st.st_mode):
        raise error_cls(f"Target path '{display_path}' is a directory, expected a file.")
    if not stat.S_ISREG(st.st_mode):
        raise error_cls(f"Target path '{display_path}' is not a regular file.")
    nlink = getattr(st, "st_nlink", 1)
    if nlink > 1:
        raise error_cls(
            f"Hard link detected on target '{display_path}' (links: {nlink}). Write blocked."
        )
    return st


def _write_all_fd(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        n = os.write(fd, view[written:])
        if n <= 0:
            raise OSError("Short write (0 bytes written) to file descriptor.")
        written += n


def safe_read_bytes(
    workspace_root: Path,
    rel_path: str,
    *,
    error_cls: Type[Exception] = PermissionError,
) -> bytes:
    """Read target file bytes while blocking symlink and hardlink escapes."""
    _, clean_parts = normalize_relative_target(rel_path, error_cls=error_cls)
    resolve_safe_workspace_target(workspace_root, rel_path, check_existing_hardlink=True, error_cls=error_cls)

    if supports_posix_dir_fd():
        parent_fd, leaf = _open_parent_dir_fd_posix(
            workspace_root, clean_parts, create_parents=False, error_cls=error_cls
        )
        try:
            try:
                fd = os.open(
                    leaf,
                    os.O_RDONLY | os.O_NOFOLLOW | _O_CLOEXEC,
                    dir_fd=parent_fd,
                )
            except OSError as exc:
                raise _map_posix_open_error(exc, rel_path, error_cls) from exc

            try:
                _check_regular_single_link_fstat(fd, rel_path, error_cls)
            except Exception:
                os.close(fd)
                raise

            with os.fdopen(fd, "rb") as f:
                return f.read()
        finally:
            os.close(parent_fd)

    # Windows fallback: immediate pre-open lstat + post-open inode verification
    target = resolve_safe_workspace_target(
        workspace_root, rel_path, check_existing_hardlink=True, error_cls=error_cls
    )
    lst = assert_not_hardlinked(target, rel_path, error_cls=error_cls)
    fd = os.open(str(target), os.O_RDONLY | _O_BINARY)
    try:
        fst = _check_regular_single_link_fstat(fd, rel_path, error_cls)
        if lst.st_ino and fst.st_ino and (fst.st_dev, fst.st_ino) != (lst.st_dev, lst.st_ino):
            raise error_cls(f"File identity changed during open for '{rel_path}'.")
    except Exception:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as f:
        return f.read()


def safe_write_bytes(
    workspace_root: Path,
    rel_path: str,
    data: bytes,
    *,
    create_parents: bool = True,
    allow_existing: bool = True,
    error_cls: Type[Exception] = PermissionError,
) -> None:
    """Create or overwrite a workspace file without following symlinks or hardlinks."""
    _, clean_parts = normalize_relative_target(rel_path, error_cls=error_cls)
    resolve_safe_workspace_target(
        workspace_root, rel_path, check_existing_hardlink=True, error_cls=error_cls
    )

    if supports_posix_dir_fd():
        parent_fd, leaf = _open_parent_dir_fd_posix(
            workspace_root,
            clean_parts,
            create_parents=create_parents,
            error_cls=error_cls,
        )
        try:
            try:
                fd = os.open(
                    leaf,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | _O_CLOEXEC,
                    0o644,
                    dir_fd=parent_fd,
                )
            except FileExistsError:
                if not allow_existing:
                    raise error_cls(f"Target '{rel_path}' already exists.")
                try:
                    lst = os.lstat(leaf, dir_fd=parent_fd)
                except OSError as exc:
                    raise _map_posix_open_error(exc, rel_path, error_cls) from exc
                if stat.S_ISLNK(lst.st_mode):
                    raise error_cls(f"Symlink detected at target path '{rel_path}'.")
                if stat.S_ISDIR(lst.st_mode):
                    raise error_cls(f"Target path '{rel_path}' is a directory, expected a file.")
                if getattr(lst, "st_nlink", 1) > 1:
                    raise error_cls(
                        f"Hard link detected on target '{rel_path}' (links: {lst.st_nlink}). Write blocked."
                    )
                try:
                    fd = os.open(
                        leaf,
                        os.O_WRONLY | os.O_NOFOLLOW | _O_CLOEXEC,
                        dir_fd=parent_fd,
                    )
                except OSError as exc:
                    raise _map_posix_open_error(exc, rel_path, error_cls) from exc
                try:
                    fst = _check_regular_single_link_fstat(fd, rel_path, error_cls)
                    if (fst.st_dev, fst.st_ino) != (lst.st_dev, lst.st_ino):
                        raise error_cls(f"Target '{rel_path}' was substituted during open.")
                    os.ftruncate(fd, 0)
                except Exception:
                    os.close(fd)
                    raise
            except OSError as exc:
                raise _map_posix_open_error(exc, rel_path, error_cls) from exc

            try:
                _write_all_fd(fd, data)
            finally:
                os.close(fd)
            return
        finally:
            os.close(parent_fd)

    # Windows fallback: validate parent chain, create parents safely, re-check, and write
    ws_resolved = workspace_root.resolve()
    cursor_raw = workspace_root
    cursor_res = ws_resolved
    for part in clean_parts[:-1]:
        cursor_raw = cursor_raw / part
        cursor_res = cursor_res / part
        if is_symlink_or_reparse_point(cursor_raw) or is_symlink_or_reparse_point(cursor_res):
            raise error_cls(f"Symlink detected in ancestor directory of '{rel_path}' at '{part}'.")
        if not os.path.lexists(cursor_raw):
            if not create_parents:
                raise FileNotFoundError(f"Parent directory missing for '{rel_path}'.")
            cursor_raw.mkdir(exist_ok=True)
            if is_symlink_or_reparse_point(cursor_raw):
                raise error_cls(f"Symlink substituted during directory creation at '{part}'.")

    target = resolve_safe_workspace_target(
        workspace_root, rel_path, check_existing_hardlink=True, error_cls=error_cls
    )
    try:
        fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o644)
    except FileExistsError:
        if not allow_existing:
            raise error_cls(f"Target '{rel_path}' already exists.")
        lst = assert_not_hardlinked(target, rel_path, error_cls=error_cls)
        fd = os.open(str(target), os.O_WRONLY | _O_BINARY)
        try:
            # Re-verify no ancestor became a junction/symlink before truncation
            resolve_safe_workspace_target(
                workspace_root, rel_path, check_existing_hardlink=True, error_cls=error_cls
            )
            fst = _check_regular_single_link_fstat(fd, rel_path, error_cls)
            if lst.st_ino and fst.st_ino and (fst.st_dev, fst.st_ino) != (lst.st_dev, lst.st_ino):
                raise error_cls(f"Target '{rel_path}' was substituted during open.")
            os.ftruncate(fd, 0)
        except Exception:
            os.close(fd)
            raise

    try:
        _write_all_fd(fd, data)
    finally:
        os.close(fd)


def safe_modify_text(
    workspace_root: Path,
    rel_path: str,
    transform_fn: Callable[[str], str],
    *,
    error_cls: Type[Exception] = PermissionError,
) -> None:
    """Read, transform, and rewrite an existing workspace file with inode verification."""
    _, clean_parts = normalize_relative_target(rel_path, error_cls=error_cls)
    resolve_safe_workspace_target(
        workspace_root, rel_path, check_existing_hardlink=True, error_cls=error_cls
    )

    if supports_posix_dir_fd():
        parent_fd, leaf = _open_parent_dir_fd_posix(
            workspace_root, clean_parts, create_parents=False, error_cls=error_cls
        )
        try:
            try:
                rfd = os.open(
                    leaf, os.O_RDONLY | os.O_NOFOLLOW | _O_CLOEXEC, dir_fd=parent_fd
                )
            except OSError as exc:
                raise _map_posix_open_error(exc, rel_path, error_cls) from exc

            try:
                rst = _check_regular_single_link_fstat(rfd, rel_path, error_cls)
                orig_dev_ino = (rst.st_dev, rst.st_ino)
            except Exception:
                os.close(rfd)
                raise

            with os.fdopen(rfd, "rb") as rf:
                original_text = (
                    rf.read()
                    .decode("utf-8", errors="replace")
                    .replace("\r\n", "\n")
                    .replace("\r", "\n")
                )

            patched_bytes = transform_fn(original_text).encode("utf-8")

            try:
                wfd = os.open(
                    leaf, os.O_WRONLY | os.O_NOFOLLOW | _O_CLOEXEC, dir_fd=parent_fd
                )
            except OSError as exc:
                raise _map_posix_open_error(exc, rel_path, error_cls) from exc

            try:
                wst = _check_regular_single_link_fstat(wfd, rel_path, error_cls)
                if (wst.st_dev, wst.st_ino) != orig_dev_ino:
                    raise error_cls(
                        f"Target '{rel_path}' inode changed between read and write (TOCTOU blocked)."
                    )
                os.ftruncate(wfd, 0)
                _write_all_fd(wfd, patched_bytes)
            finally:
                os.close(wfd)
            return
        finally:
            os.close(parent_fd)

    # Windows fallback
    target = resolve_safe_workspace_target(
        workspace_root, rel_path, check_existing_hardlink=True, error_cls=error_cls
    )
    lst = assert_not_hardlinked(target, rel_path, error_cls=error_cls)
    rfd = os.open(str(target), os.O_RDONLY | _O_BINARY)
    try:
        rst = _check_regular_single_link_fstat(rfd, rel_path, error_cls)
        orig_dev_ino = (rst.st_dev, rst.st_ino)
        if lst.st_ino and rst.st_ino and orig_dev_ino != (lst.st_dev, lst.st_ino):
            raise error_cls(f"File identity changed during read open for '{rel_path}'.")
    except Exception:
        os.close(rfd)
        raise

    with os.fdopen(rfd, "rb") as rf:
        original_text = (
            rf.read()
            .decode("utf-8", errors="replace")
            .replace("\r\n", "\n")
            .replace("\r", "\n")
        )

    patched_bytes = transform_fn(original_text).encode("utf-8")

    resolve_safe_workspace_target(
        workspace_root, rel_path, check_existing_hardlink=True, error_cls=error_cls
    )
    wfd = os.open(str(target), os.O_WRONLY | _O_BINARY)
    try:
        wst = _check_regular_single_link_fstat(wfd, rel_path, error_cls)
        if orig_dev_ino[1] and wst.st_ino and (wst.st_dev, wst.st_ino) != orig_dev_ino:
            raise error_cls(
                f"Target '{rel_path}' inode changed between read and write (TOCTOU blocked)."
            )
        os.ftruncate(wfd, 0)
        _write_all_fd(wfd, patched_bytes)
    finally:
        os.close(wfd)


def safe_delete_file(
    workspace_root: Path,
    rel_path: str,
    *,
    missing_ok: bool = False,
    error_cls: Type[Exception] = PermissionError,
) -> bool:
    """Delete a regular single-link workspace file without traversing symlinks."""
    _, clean_parts = normalize_relative_target(rel_path, error_cls=error_cls)
    try:
        resolve_safe_workspace_target(
            workspace_root, rel_path, check_existing_hardlink=True, error_cls=error_cls
        )
    except FileNotFoundError:
        if missing_ok:
            return False
        raise

    if supports_posix_dir_fd():
        try:
            parent_fd, leaf = _open_parent_dir_fd_posix(
                workspace_root, clean_parts, create_parents=False, error_cls=error_cls
            )
        except FileNotFoundError:
            if missing_ok:
                return False
            raise
        try:
            try:
                lst = os.lstat(leaf, dir_fd=parent_fd)
            except FileNotFoundError:
                if missing_ok:
                    return False
                raise
            except OSError as exc:
                raise _map_posix_open_error(exc, rel_path, error_cls) from exc

            if stat.S_ISLNK(lst.st_mode):
                raise error_cls(f"Symlink detected at target path '{rel_path}'.")
            if stat.S_ISDIR(lst.st_mode):
                raise error_cls(f"Target path '{rel_path}' is a directory, expected a file.")
            if getattr(lst, "st_nlink", 1) > 1:
                raise error_cls(
                    f"Hard link detected on target '{rel_path}' (links: {lst.st_nlink}). Delete blocked."
                )

            try:
                os.unlink(leaf, dir_fd=parent_fd)
            except FileNotFoundError:
                if missing_ok:
                    return False
                raise
            except OSError as exc:
                raise _map_posix_open_error(exc, rel_path, error_cls) from exc
            return True
        finally:
            os.close(parent_fd)

    # Windows fallback
    target = resolve_safe_workspace_target(
        workspace_root, rel_path, check_existing_hardlink=True, error_cls=error_cls
    )
    if not os.path.lexists(target):
        if missing_ok:
            return False
        raise FileNotFoundError(f"Target file '{rel_path}' does not exist.")
    assert_not_hardlinked(target, rel_path, error_cls=error_cls)
    os.unlink(str(target))
    return True
