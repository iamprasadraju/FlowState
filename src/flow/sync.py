from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from tui.contracts import FlowBackendError

from .config import FLOW_DIR_NAME, ensure_local_git_exclude

FLOW_STATE_REF = "refs/flow/state"
DEFAULT_REMOTE = "origin"


def _run_git(
    root: Path,
    args: list[str],
    *,
    env: dict[str, str] | None = None,
    binary: bool = False,
) -> subprocess.CompletedProcess[bytes] | subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            env=env,
            capture_output=True,
            text=not binary,
            check=False,
        )
    except OSError as error:
        raise FlowBackendError(f"git command failed: {error}") from error


def _require_git_root(root: Path) -> Path:
    completed = _run_git(root, ["rev-parse", "--show-toplevel"])
    if completed.returncode != 0:
        raise FlowBackendError(f"Not a git repository: {root}")
    top = Path(str(completed.stdout).strip()).resolve()
    if top != root.resolve():
        raise FlowBackendError(
            f"Run Flow sync from the git repository root: {top}"
        )
    return top


def _validate_tar_member(member: tarfile.TarInfo) -> Path:
    rel = PurePosixPath(member.name)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts or rel.parts[0] != FLOW_DIR_NAME:
        raise FlowBackendError(f"Refusing unsafe path in Flow snapshot: {member.name}")
    if member.issym() or member.islnk() or not (member.isdir() or member.isfile()):
        raise FlowBackendError(f"Refusing unsupported entry in Flow snapshot: {member.name}")
    return Path(*rel.parts)


def push_flow_state(root: Path, *, remote: str = DEFAULT_REMOTE) -> str:
    """Snapshot `.flow/` as a single parentless commit and force-push to `refs/flow/state`."""
    git_root = _require_git_root(root)
    dot_flow = git_root / FLOW_DIR_NAME
    if not dot_flow.is_dir():
        raise FlowBackendError(
            f".flow directory not found in {git_root}. Run 'flow init' first."
        )

    with tempfile.TemporaryDirectory(prefix="flow-git-index-") as tmp:
        env = dict(os.environ)
        env["GIT_INDEX_FILE"] = str(Path(tmp) / "index")

        add_res = _run_git(
            git_root,
            [f"--work-tree={git_root}", "add", "-f", "--", FLOW_DIR_NAME],
            env=env,
        )
        if add_res.returncode != 0:
            raise FlowBackendError(f"Could not stage .flow: {str(add_res.stderr).strip()}")

        tree_res = _run_git(git_root, ["write-tree"], env=env)
        if tree_res.returncode != 0:
            raise FlowBackendError(f"Could not write Flow tree: {str(tree_res.stderr).strip()}")
        tree_sha = str(tree_res.stdout).strip()

        commit_res = _run_git(
            git_root,
            ["-c", "commit.gpgsign=false", "commit-tree", tree_sha, "-m", "flow state snapshot"],
            env=env,
        )
        if commit_res.returncode != 0:
            raise FlowBackendError(
                f"Could not create Flow snapshot commit: {str(commit_res.stderr).strip()}"
            )
        commit_sha = str(commit_res.stdout).strip()

    push_res = _run_git(
        git_root,
        ["push", "--force", remote, f"{commit_sha}:{FLOW_STATE_REF}"],
    )
    if push_res.returncode != 0:
        raise FlowBackendError(
            f"Could not push {FLOW_STATE_REF} to '{remote}': {str(push_res.stderr).strip()}"
        )

    _run_git(git_root, ["update-ref", FLOW_STATE_REF, commit_sha])
    ensure_local_git_exclude(git_root)
    return commit_sha


def pull_flow_state(root: Path, *, remote: str = DEFAULT_REMOTE) -> Path:
    """Fetch `refs/flow/state` and replace local `.flow/` without touching code or branches."""
    git_root = _require_git_root(root)
    fetch_res = _run_git(
        git_root,
        ["fetch", "--force", remote, f"{FLOW_STATE_REF}:{FLOW_STATE_REF}"],
    )
    if fetch_res.returncode != 0:
        stderr = str(fetch_res.stderr).strip()
        if "couldn't find remote ref" in stderr.lower():
            raise FlowBackendError(
                f"No Flow state found on remote '{remote}' ({FLOW_STATE_REF})."
            )
        raise FlowBackendError(
            f"Could not fetch {FLOW_STATE_REF} from '{remote}': {stderr}"
        )

    archive_res = _run_git(
        git_root,
        ["archive", "--format=tar", FLOW_STATE_REF, "--", FLOW_DIR_NAME],
        binary=True,
    )
    if archive_res.returncode != 0:
        stderr = archive_res.stderr.decode("utf-8", errors="replace").strip() if isinstance(archive_res.stderr, bytes) else str(archive_res.stderr).strip()
        raise FlowBackendError(f"Could not read Flow snapshot: {stderr}")

    raw_tar = archive_res.stdout if isinstance(archive_res.stdout, bytes) else archive_res.stdout.encode("utf-8")
    dot_flow = git_root / FLOW_DIR_NAME
    with tempfile.TemporaryDirectory(prefix=".flow-pull-", dir=git_root) as tmp:
        stage_root = Path(tmp)
        with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:") as archive:
            for member in archive.getmembers():
                rel_path = _validate_tar_member(member)
                dest = stage_root / rel_path
                if member.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                else:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    extracted = archive.extractfile(member)
                    if extracted is None:
                        continue
                    with extracted, dest.open("wb") as handle:
                        shutil.copyfileobj(extracted, handle)
        staged_flow = stage_root / FLOW_DIR_NAME
        if not staged_flow.is_dir():
            raise FlowBackendError("Flow snapshot did not contain a .flow directory.")
        backup = stage_root / ".flow-backup"
        had_existing = dot_flow.exists()
        if had_existing:
            os.replace(dot_flow, backup)
        try:
            os.replace(staged_flow, dot_flow)
        except BaseException:
            if had_existing and backup.exists() and not dot_flow.exists():
                os.replace(backup, dot_flow)
            raise

    ensure_local_git_exclude(git_root)
    return dot_flow
