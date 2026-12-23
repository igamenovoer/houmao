"""Workspace-trust pre-seeding for managed Kimi Code homes.

Kimi Code 0.34+ gates project-level MCP config behind a per-workspace trust
record and, in the TUI, blocks startup on a "Trust this folder?" / "Trust this
project?" modal when the record is absent. The trust check is presence-only:
the workspace is trusted when a JSON document exists at
``$KIMI_CODE_HOME/workspace-trust/<encodeWorkDirKey(root)>``.

Kimi Code 2.10+ keys both workspace trust and session storage by the enclosing
Git project root (including the main repository root for linked Git worktrees)
when launched inside a Git repository, while earlier releases key on the exact
working directory. Houmao pre-seeds both the exact working directory and any
distinct enclosing Git roots for unattended managed launches so the modal never
mounts. The key algorithm mirrors Kimi's ``encodeWorkDirKey``
(``packages/agent-core-v2/src/_base/utils/workdir-slug.ts``) and is pinned by a
live-recorded test vector.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Final, Literal

KIMI_WORKSPACE_TRUST_DIRNAME: Final[str] = "workspace-trust"
_KIMI_WORKDIR_KEY_PREFIX: Final[str] = "wd_"
_KIMI_WORKDIR_HASH_LENGTH: Final[int] = 12
_KIMI_WORKDIR_SLUG_MAX_LENGTH: Final[int] = 40
_KIMI_SLUG_UNSAFE_PATTERN: Final[re.Pattern[str]] = re.compile(r"[^a-z0-9._-]+")
_KIMI_SLUG_EDGE_DASHES_PATTERN: Final[re.Pattern[str]] = re.compile(r"^-+|-+$")
_MAX_GIT_POINTER_BYTES: Final[int] = 4096


class KimiWorkspaceTrustError(ValueError):
    """Raised when Houmao cannot pre-seed Kimi's workspace-trust record."""


@dataclass(frozen=True)
class KimiWorkspaceTrustProjection:
    """Result and provenance for one workspace-trust pre-seed."""

    state: Literal["projected", "unchanged"]
    path: Path
    workspace_key: str
    workdir: Path
    changed: bool
    additional_paths: tuple[Path, ...] = ()
    additional_workspace_keys: tuple[str, ...] = ()
    additional_workdirs: tuple[Path, ...] = ()

    def to_payload(self) -> dict[str, object]:
        """Return a JSON-serializable provenance payload."""

        payload: dict[str, object] = {
            "state": self.state,
            "path": str(self.path),
            "workspace_key": self.workspace_key,
            "workdir": str(self.workdir),
            "changed": self.changed,
        }
        if self.additional_paths:
            payload["additional_paths"] = [str(item) for item in self.additional_paths]
            payload["additional_workspace_keys"] = list(self.additional_workspace_keys)
            payload["additional_workdirs"] = [str(item) for item in self.additional_workdirs]
        return payload


def kimi_workdir_slug(name: str) -> str:
    """Mirror Kimi's ``slugifyWorkDirName`` for one path basename."""

    slug = _KIMI_SLUG_UNSAFE_PATTERN.sub("-", name.lower())
    slug = _KIMI_SLUG_EDGE_DASHES_PATTERN.sub("", slug)
    slug = slug[:_KIMI_WORKDIR_SLUG_MAX_LENGTH]
    slug = _KIMI_SLUG_EDGE_DASHES_PATTERN.sub("", slug)
    if slug in {"", ".", ".."}:
        return "workspace"
    return slug


def kimi_workdir_key(workdir: Path | str) -> str:
    """Mirror Kimi's ``encodeWorkDirKey`` for one working directory."""

    normalized = str(workdir).replace("\\", "/").rstrip("/")
    base = normalized.split("/")[-1] if normalized.split("/") else normalized
    slug = kimi_workdir_slug(base)
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:_KIMI_WORKDIR_HASH_LENGTH]
    return f"{_KIMI_WORKDIR_KEY_PREFIX}{slug}_{digest}"


def _read_small_utf8(path: Path) -> str | None:
    """Read a bounded Git pointer file without following arbitrarily large targets."""

    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_GIT_POINTER_BYTES + 1)
    except OSError:
        return None
    if not raw or len(raw) > _MAX_GIT_POINTER_BYTES:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _resolve_linked_git_main_root(worktree_root: Path, dot_git_file: Path) -> Path | None:
    """Resolve the main repository root when ``.git`` is a linked worktree pointer file."""

    text = _read_small_utf8(dot_git_file)
    if text is None:
        return None
    first_line = text.splitlines()[0].strip() if text.splitlines() else ""
    if not first_line.lower().startswith("gitdir:"):
        return None
    raw_gitdir = first_line[len("gitdir:") :].strip()
    if not raw_gitdir:
        return None
    try:
        gitdir = (worktree_root / raw_gitdir).resolve()
        if not gitdir.is_dir():
            return None
        commondir_file = gitdir / "commondir"
        if not commondir_file.is_file():
            return None
        commondir_text = _read_small_utf8(commondir_file)
        if commondir_text is None:
            return None
        raw_common = commondir_text.strip()
        if not raw_common:
            return None
        common_git_dir = (gitdir / raw_common).resolve()
        if common_git_dir.name == ".git" and common_git_dir.parent.is_dir():
            return common_git_dir.parent.resolve()
    except OSError:
        return None
    return None


def resolve_kimi_git_project_root(working_directory: Path) -> Path | None:
    """Return the enclosing Git project root used by Kimi 2.10+ when distinct from cwd.

    Walks upward from ``working_directory`` looking for the nearest ``.git``
    directory or pointer file. For linked Git worktrees whose ``.git`` file
    points to a worktree metadata directory containing ``commondir``, resolves
    to the main repository root (matching Kimi 2.10.1's project key). Returns
    ``None`` when ``working_directory`` is not inside a Git repository or is
    already that project root.
    """

    resolved = working_directory.resolve()
    for candidate in (resolved, *resolved.parents):
        dot_git = candidate / ".git"
        try:
            is_dir = dot_git.is_dir()
            is_file = False if is_dir else dot_git.is_file()
        except OSError:
            continue
        if is_dir:
            return candidate if candidate != resolved else None
        if is_file:
            main_root = _resolve_linked_git_main_root(candidate, dot_git)
            project_root = main_root if main_root is not None else candidate
            return project_root if project_root != resolved else None
    return None


def kimi_project_workspace_roots(working_directory: Path) -> tuple[Path, ...]:
    """Return ordered, deduplicated workspace roots for Kimi trust and session lookup.

    Always places the exact resolved ``working_directory`` first (for Kimi
    <=2.6 and plain directories), followed by any distinct enclosing Git
    worktree root and main repository root (for Kimi 2.10+ inside repo
    subdirectories or linked Git worktrees).
    """

    resolved = working_directory.resolve()
    roots: list[Path] = [resolved]
    for candidate in (resolved, *resolved.parents):
        dot_git = candidate / ".git"
        try:
            is_dir = dot_git.is_dir()
            is_file = False if is_dir else dot_git.is_file()
        except OSError:
            continue
        if is_dir:
            if candidate not in roots:
                roots.append(candidate)
            break
        if is_file:
            if candidate not in roots:
                roots.append(candidate)
            main_root = _resolve_linked_git_main_root(candidate, dot_git)
            if main_root is not None and main_root not in roots:
                roots.append(main_root)
            break
    return tuple(roots)


def render_kimi_workspace_trust(workdir: Path, *, trusted_at_ms: int) -> str:
    """Render the canonical trust-record bytes for one working directory."""

    return json.dumps({"root": str(workdir), "trustedAt": trusted_at_ms}, separators=(",", ":"))


def _ensure_single_workspace_trust(
    *,
    trust_dir: Path,
    workdir: Path,
    trusted_at_ms: int,
) -> tuple[Path, str, bool]:
    """Atomically ensure one workspace-trust record inside ``trust_dir``."""

    key = kimi_workdir_key(workdir)
    target = trust_dir / key
    if target.parent != trust_dir:
        raise KimiWorkspaceTrustError(
            f"Cannot pre-seed Kimi workspace trust at `{target}`: path escaped trust directory."
        )
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise KimiWorkspaceTrustError(
            f"Cannot pre-seed Kimi workspace trust at `{target}`: path is not a regular file."
        )
    if target.is_file() and _record_matches(target, workdir):
        return target, key, False
    rendered = render_kimi_workspace_trust(workdir, trusted_at_ms=trusted_at_ms)
    try:
        _atomic_write_text(target, rendered)
    except OSError as exc:
        raise KimiWorkspaceTrustError(
            f"Cannot pre-seed Kimi workspace trust at `{target}`: {exc}."
        ) from exc
    return target, key, True


def ensure_kimi_workspace_trust(
    *,
    home_path: Path,
    working_directory: Path,
    trusted_at_ms: int | None = None,
) -> KimiWorkspaceTrustProjection:
    """Atomically pre-seed Kimi's workspace-trust record(s) for one workdir.

    Pre-seeds the exact ``working_directory`` plus any distinct enclosing Git
    worktree/project root so both Kimi <=2.6 and Kimi 2.10+ treat the workspace
    as trusted without mounting the startup trust modal. Records are
    content-stable apart from ``trustedAt``: matching existing records are left
    untouched so repeated provider starts do not churn the files.
    """

    resolved_home = home_path.resolve()
    trust_dir = resolved_home / KIMI_WORKSPACE_TRUST_DIRNAME
    if trust_dir.is_symlink() or (trust_dir.exists() and not trust_dir.is_dir()):
        raise KimiWorkspaceTrustError(
            f"Cannot pre-seed Kimi workspace trust under `{trust_dir}`: path is not a directory."
        )

    effective_trusted_at_ms = (
        trusted_at_ms if trusted_at_ms is not None else int(time.time() * 1000)
    )
    candidate_roots = kimi_project_workspace_roots(working_directory)
    resolved_workdir = candidate_roots[0]
    primary_path, primary_key, any_changed = _ensure_single_workspace_trust(
        trust_dir=trust_dir,
        workdir=resolved_workdir,
        trusted_at_ms=effective_trusted_at_ms,
    )

    additional_paths: list[Path] = []
    additional_keys: list[str] = []
    additional_workdirs: list[Path] = []
    for extra_root in candidate_roots[1:]:
        extra_path, extra_key, extra_changed = _ensure_single_workspace_trust(
            trust_dir=trust_dir,
            workdir=extra_root,
            trusted_at_ms=effective_trusted_at_ms,
        )
        additional_paths.append(extra_path)
        additional_keys.append(extra_key)
        additional_workdirs.append(extra_root)
        any_changed = any_changed or extra_changed

    return KimiWorkspaceTrustProjection(
        state="projected" if any_changed else "unchanged",
        path=primary_path,
        workspace_key=primary_key,
        workdir=resolved_workdir,
        changed=any_changed,
        additional_paths=tuple(additional_paths),
        additional_workspace_keys=tuple(additional_keys),
        additional_workdirs=tuple(additional_workdirs),
    )


def _record_matches(path: Path, workdir: Path) -> bool:
    """Return True when an existing record already trusts *workdir*.

    Kimi treats record presence as trusted state; Houmao additionally repairs
    records whose payload names a different root or cannot be parsed.
    """

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(payload, dict) and payload.get("root") == str(workdir)


def _atomic_write_text(path: Path, text: str) -> None:
    """Write UTF-8 text through same-directory atomic replacement."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
            temp_path = Path(handle.name)
        temp_path.chmod(0o600)
        os.replace(temp_path, path)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink(missing_ok=True)
