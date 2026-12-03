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
        parent = home.parent
        while parent != parent.parent:
            mode = stat.S_IMODE(parent.stat().st_mode)
            os.chmod(parent, mode | 0o011)
            parent = parent.parent
    return NativeProcessIdentity(uid=uid, gid=gid)
