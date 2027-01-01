from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from tui.app import FlowTUI
from tui.contracts import FlowBackendError, IssueSummary

from .backend import LocalFlowBackend
from .config import (
    config_file,
    get_config_value,
    load_flow_config,
    serialize_flow_config,
    set_config_value,
    unset_config_value,
)
from .helpers import (
    create_issue,
    editor_command,
    flow_dir,
    init_flow,
    require_flow_root,
)
from .sync import DEFAULT_REMOTE, FLOW_STATE_REF, pull_flow_state, push_flow_state


def flow_init(path: str | Path = ".") -> None:
    root, created_dir, created_config, excluded = init_flow(path)
    if not created_dir and not created_config:
        print(f"Flow already initialized in {flow_dir(root)}")
    else:
        print(f"Initialized Flow in {flow_dir(root)}")
    if excluded:
        print("Added /.flow/ to .git/info/exclude")


def flow_create(parts: Sequence[str], path: str | Path = ".") -> IssueSummary:
    root = require_flow_root(path)
    summary = create_issue(root, parts)
    print(f"Created issue #{summary.id}: {summary.title}")
    return summary


def format_issue_list(issues: Sequence[IssueSummary]) -> str:
    if not issues:
        return "No issues yet. Create one with: flow create \"#<id> <title>\""
    id_w = max(2, max(len(issue.id) for issue in issues))
    state_w = max(5, max(len(issue.state or "—") for issue in issues))
    prio_w = max(4, max(len(issue.priority or "—") for issue in issues))
    type_w = max(4, max(len(issue.type or "—") for issue in issues))
    due_w = 10
    lines = [
        f"{'ID':<{id_w}}  {'STATE':<{state_w}}  {'PRIO':<{prio_w}}  {'TYPE':<{type_w}}  {'DUE':<{due_w}}  TITLE"
    ]
    for issue in issues:
        due = issue.due.isoformat() if issue.due is not None else "—"
        lines.append(
            f"{issue.id:<{id_w}}  {(issue.state or '—'):<{state_w}}  "
            f"{(issue.priority or '—'):<{prio_w}}  {(issue.type or '—'):<{type_w}}  "
            f"{due:<{due_w}}  {issue.title}"
        )
    return "\n".join(lines)


def flow_list(path: str | Path = ".") -> list[IssueSummary]:
    backend = LocalFlowBackend(path)
    snapshot = backend.load_project()
    print(format_issue_list(snapshot.issues))
    return list(snapshot.issues)


def flow_config_show(path: str | Path = ".") -> None:
    root = require_flow_root(path)
    cfg = load_flow_config(root)
    print(serialize_flow_config(cfg), end="")


def flow_config_get(key: str, path: str | Path = ".") -> str:
    root = require_flow_root(path)
    value = get_config_value(load_flow_config(root), key)
    print(value)
    return value


def flow_config_set(key: str, value: str, path: str | Path = ".") -> None:
    root = require_flow_root(path)
    canonical, saved, _ = set_config_value(root, key, value)
    print(f"{canonical} = {saved}")


def flow_config_unset(key: str, path: str | Path = ".") -> None:
    root = require_flow_root(path)
    canonical, reset_value, _ = unset_config_value(root, key)
    print(f"Reset {canonical} = {reset_value}")


def flow_config_path(path: str | Path = ".") -> Path:
    root = require_flow_root(path)
    cfg_path = config_file(root)
    print(cfg_path)
    return cfg_path


def flow_config_edit(path: str | Path = ".") -> None:
    root = require_flow_root(path)
    cfg_path = config_file(root)
    if not cfg_path.exists():
        init_flow(root)
    command = editor_command()
    try:
        subprocess.run([*command, str(cfg_path)], check=True)
    except FileNotFoundError as error:
        raise FlowBackendError(f"Editor not found: {command[0]}") from error
    except subprocess.CalledProcessError as error:
        raise FlowBackendError(f"Editor exited with status {error.returncode}") from error
    load_flow_config(root)
    print(f"Config valid: {cfg_path}")


def flow_push(path: str | Path = ".", *, remote: str = DEFAULT_REMOTE) -> str:
    root = require_flow_root(path)
    commit_sha = push_flow_state(root, remote=remote)
    print(f"Pushed .flow snapshot to {remote} ({FLOW_STATE_REF} @ {commit_sha[:7]})")
    return commit_sha


def flow_pull(path: str | Path = ".", *, remote: str = DEFAULT_REMOTE) -> Path:
    dot_flow = pull_flow_state(Path(path).expanduser().resolve(), remote=remote)
    print(f"Pulled .flow snapshot from {remote} ({FLOW_STATE_REF}) into {dot_flow}")
    return dot_flow


def flow_open_tui(path: str | Path = ".") -> None:
    backend = LocalFlowBackend(path)
    FlowTUI(backend).run()


if __name__ == "__main__":
    try:
        flow_list()
    except Exception as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)
