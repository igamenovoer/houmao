"""Apply an explicit native-child identity inside an operator-owned container."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import stat


@dataclass(frozen=True)
class NativeProcessIdentity:
    """Hold the non-root UID and GID selected for a native child."""

    uid: int
    gid: int


def ensure_native_ancestor_traversal(paths: Sequence[Path]) -> None:
    """Ensure every ancestor of the selected paths grants traverse-only (0o011) access.

    Parameters
    ----------
    paths:
        Absolute native home or dispatch-fence paths whose ancestors must remain
        traversable by the non-root native child without exposing directory listings
        or write access.
    """

    visited: set[Path] = set()
    for raw_path in paths:
        path = Path(raw_path)
        if not path.is_absolute():
            raise ValueError("Native traversal paths must be absolute")
        parent = path.parent
        while parent != parent.parent:
            if parent not in visited:
                visited.add(parent)
                mode = stat.S_IMODE(parent.stat().st_mode)
                if (mode & 0o011) != 0o011:
                    os.chmod(parent, mode | 0o011)
            parent = parent.parent


def ancestors_allow_native_traversal(paths: Sequence[Path]) -> bool:
    """Return whether every ancestor of the selected paths grants 0o011 traversal."""

    visited: set[Path] = set()
    for raw_path in paths:
        path = Path(raw_path)
        if not path.is_absolute():
            return False
        parent = path.parent
        while parent != parent.parent:
            if parent not in visited:
                visited.add(parent)
                try:
                    info = parent.stat()
                except OSError:
                    return False
                if not stat.S_ISDIR(info.st_mode) or (stat.S_IMODE(info.st_mode) & 0o011) != 0o011:
                    return False
            parent = parent.parent
    return True


def prepare_native_identity(
    environment: Mapping[str, str], homes: Sequence[Path]
) -> NativeProcessIdentity | None:
    """Prepare private native homes for an explicitly selected child identity.

    Parameters
    ----------
    environment:
        Owner-selected environment. Both ``NATIVE_PROCESS_UID`` and
        ``NATIVE_PROCESS_GID`` enable the opt-in root-controller boundary.
    homes:
        Already materialized native homes whose contents the child must use.

    Returns
    -------
    NativeProcessIdentity or None
        Child subprocess credentials, or no identity override by default.

    Notes
    -----
    Ownership changes stay inside the native homes. Ancestors gain traversal
    permission only; operator files and authorization storage retain ownership
    and their private modes. Symlink targets are never followed.
    """
    uid_text = environment.get("NATIVE_PROCESS_UID")
    gid_text = environment.get("NATIVE_PROCESS_GID")
    if uid_text is None and gid_text is None:
        return None
    if uid_text is None or gid_text is None:
        raise ValueError("Native child identity requires both UID and GID")
    try:
        uid, gid = int(uid_text), int(gid_text)
    except ValueError as exc:
        raise ValueError("Native UID and GID must be positive integers") from exc
    if uid <= 0 or gid <= 0 or os.geteuid() != 0:
        raise ValueError("Native identity selection requires a root controller and non-root child")
    selected = list(homes)
    if home_value := environment.get("NATIVE_PROCESS_HOME"):
        native_home = Path(home_value)
        native_home.mkdir(parents=True, exist_ok=True, mode=0o700)
        selected.append(native_home)
    for home in selected:
        if not home.is_absolute() or not home.is_dir() or home.is_symlink():
            raise ValueError("Native homes must be existing absolute directories")
        os.chown(home, uid, gid)
        for current, directories, filenames in os.walk(home, followlinks=False):
            for name in (*directories, *filenames):
                os.chown(Path(current) / name, uid, gid, follow_symlinks=False)
    ensure_native_ancestor_traversal(selected)
    return NativeProcessIdentity(uid=uid, gid=gid)
