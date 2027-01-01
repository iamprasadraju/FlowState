from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from tui.contracts import FlowBackendError, IssueDetail, IssueSummary

from .config import (
    CONFIG_FILE_NAME,
    DEFAULT_PRIORITY,
    DEFAULT_STATE,
    DEFAULT_TYPE,
    FLOW_DIR_NAME,
    config_file,
    default_flow_config,
    ensure_local_git_exclude,
    load_config,
    load_flow_config,
    save_flow_config,
)

ISSUES_DIR_NAME = "issues"
EDITABLE_FIELDS = frozenset({"state", "priority", "type", "due"})
ISSUE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
ISSUE_TEMPLATE_BODY = """## Overview

## Tasks

## Research

## Notes

## References
"""


def _yaml_scalar(value: str) -> str:
    if not value:
        return ""
    if (
        value != value.strip()
        or any(ch in value for ch in (":", "#", '"', "'", "\n", "\r", "[", "]"))
    ):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        inner = value[1:-1]
        if value[0] == '"':
            return inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner
    return value


def _parse_tags(raw: str) -> tuple[str, ...]:
    text = raw.strip()
    if not text or text == "[]":
        return ()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    if not text:
        return ()
    items = [_strip_quotes(part.strip()) for part in text.split(",")]
    return tuple(item for item in items if item)


def _parse_date(raw: str) -> date | None:
    text = _strip_quotes(raw.strip())
    if not text or text.lower() in ("null", "none", "~"):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise FlowBackendError(f"Invalid ISO date '{text}': use YYYY-MM-DD.") from error


def _issue_id_sort_key(issue_id: str) -> tuple[int, int | str]:
    normalized = issue_id.strip()
    if normalized.isdigit():
        return (0, int(normalized))
    return (1, normalized.casefold())


def get_date() -> date:
    return date.today()


def resolve_root(path: str | Path = ".") -> Path:
    return Path(path).expanduser().resolve()


def flow_dir(root: Path) -> Path:
    return root / FLOW_DIR_NAME


def issues_dir(root: Path) -> Path:
    return flow_dir(root) / ISSUES_DIR_NAME


def flow_exists(root: str | Path = ".") -> bool:
    return flow_dir(resolve_root(root)).is_dir()


def require_flow_root(path: str | Path = ".") -> Path:
    root = resolve_root(path)
    if not root.exists():
        raise FlowBackendError(f"Path not found: {root}")
    if not root.is_dir():
        raise FlowBackendError(f"Not a directory: {root}")
    if not flow_dir(root).is_dir():
        raise FlowBackendError(
            f".flow directory not found in {root}. Run 'flow init' first."
        )
    return root


def validate_issue_id(raw_id: str) -> str:
    issue_id = raw_id.strip()
    if issue_id in (".", "..") or not ISSUE_ID_RE.fullmatch(issue_id):
        raise FlowBackendError(
            f"Invalid issue ID '{raw_id}'. Use letters, numbers, '.', '_', or '-'."
        )
    return issue_id


def parse_create_spec(parts: Sequence[str]) -> tuple[str, str]:
    raw = " ".join(part for part in parts if part is not None).strip()
    if not raw:
        raise FlowBackendError('Issue ID and title are required: flow create "#<id> <title>".')
    if not raw.startswith("#"):
        raise FlowBackendError('Issue ID is required and must start with #: flow create "#<id> <title>".')
    match = re.fullmatch(r"#(\S+)\s+(.+)", raw, flags=re.DOTALL)
    if not match:
        raise FlowBackendError('Issue title is required: flow create "#<id> <title>".')
    issue_id = validate_issue_id(match.group(1))
    title = " ".join(match.group(2).split())
    if not title:
        raise FlowBackendError('Issue title is required: flow create "#<id> <title>".')
    return issue_id, title


def init_flow(path: str | Path = ".") -> tuple[Path, bool, bool, bool]:
    root = resolve_root(path)
    if root.exists() and not root.is_dir():
        raise FlowBackendError(f"Not a directory: {root}")
    dot_flow = flow_dir(root)
    created_dir = not dot_flow.exists()
    dot_flow.mkdir(parents=True, exist_ok=True)
    issues_dir(root).mkdir(parents=True, exist_ok=True)

    cfg_path = config_file(root)
    created_config = not cfg_path.exists()
    if created_config:
        save_flow_config(root, default_flow_config(root, detect_git=True))
    excluded = ensure_local_git_exclude(root)
    return root, created_dir, created_config, excluded


def format_frontmatter(summary: IssueSummary) -> str:
    tags = ", ".join(_yaml_scalar(tag) for tag in summary.tags if tag.strip())
    lines = [
        "---",
        f"id: {_yaml_scalar(summary.id)}",
        f"title: {_yaml_scalar(summary.title)}",
        f"state: {_yaml_scalar(summary.state)}",
        f"priority: {_yaml_scalar(summary.priority)}",
        f"type: {_yaml_scalar(summary.type)}",
        f"tags: [{tags}]",
        f"date: {summary.date.isoformat() if summary.date is not None else ''}",
        f"updated: {summary.updated.isoformat() if summary.updated is not None else ''}",
        f"due: {summary.due.isoformat() if summary.due is not None else ''}",
        "---",
    ]
    return "\n".join(lines) + "\n"


def parse_issue_document(path: Path, raw_text: str) -> IssueDetail:
    lines = raw_text.splitlines()
    metadata: dict[str, str] = {}
    body = raw_text
    if lines and lines[0].strip() == "---":
        end_index = None
        for index in range(1, len(lines)):
            if lines[index].strip() == "---":
                end_index = index
                break
        if end_index is not None:
            for line in lines[1:end_index]:
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or ":" not in line:
                    continue
                key, value = line.split(":", 1)
                metadata[key.strip().lower()] = value.strip()
            body = "\n".join(lines[end_index + 1 :]).lstrip("\r\n")

    issue_id = _strip_quotes(metadata.get("id", "")).strip() or path.stem
    title = _strip_quotes(metadata.get("title", "")).strip() or path.stem
    state = _strip_quotes(metadata.get("state", "")).strip()
    priority = _strip_quotes(metadata.get("priority", "")).strip()
    issue_type = _strip_quotes(metadata.get("type", "")).strip()
    link = _strip_quotes(metadata.get("link", "")).strip()
    tags = _parse_tags(metadata.get("tags", ""))
    created = _parse_date(metadata.get("date", ""))
    updated = _parse_date(metadata.get("updated", ""))
    due = _parse_date(metadata.get("due", ""))

    summary = IssueSummary(
        id=issue_id,
        title=title,
        state=state,
        priority=priority,
        type=issue_type,
        link=link,
        tags=tags,
        date=created,
        updated=updated,
        due=due,
    )
    return IssueDetail(summary=summary, markdown=body)


def issue_path(root: Path, issue_id: str) -> Path:
    validated = validate_issue_id(issue_id)
    return issues_dir(root) / f"{validated}.md"


def list_mdfiles(root: str | Path = ".") -> list[Path]:
    target = issues_dir(require_flow_root(root))
    if not target.is_dir():
        return []
    files = [path for path in target.iterdir() if path.is_file() and path.suffix == ".md"]
    files.sort(key=lambda path: _issue_id_sort_key(path.stem))
    return files


def create_issue(root: Path, parts: Sequence[str]) -> IssueSummary:
    valid_root = require_flow_root(root)
    issue_id, title = parse_create_spec(parts)
    target_dir = issues_dir(valid_root)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{issue_id}.md"
    today = get_date()
    defaults = load_flow_config(valid_root).defaults
    summary = IssueSummary(
        id=issue_id,
        title=title,
        state=defaults.state,
        priority=defaults.priority,
        type=defaults.type,
        tags=(),
        date=today,
        updated=today,
        due=None,
    )
    content = f"{format_frontmatter(summary)}\n{ISSUE_TEMPLATE_BODY}"
    try:
        with target.open("x", encoding="utf-8") as handle:
            handle.write(content)
    except FileExistsError as error:
        raise FlowBackendError(f"Issue #{issue_id} already exists.") from error
    return summary


def open_path_external(path: Path) -> None:
    if sys.platform == "darwin":
        command = ["open", str(path)]
    elif os.name == "nt":
        os.startfile(path)  # type: ignore[attr-defined]
        return
    else:
        command = ["xdg-open", str(path)]
    try:
        subprocess.run(command, check=True)
    except FileNotFoundError as error:
        raise FlowBackendError(f"Viewer not found: {command[0]}") from error
    except subprocess.CalledProcessError as error:
        raise FlowBackendError(f"Viewer exited with status {error.returncode}") from error


def editor_command() -> list[str]:
    raw = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if raw and raw.strip():
        command = shlex.split(raw)
        if command:
            return command
    candidates = ("nano", "vim", "vi")
    if os.name == "nt":
        candidates = ("notepad", *candidates)
    for candidate in candidates:
        if shutil.which(candidate):
            return [candidate]
    raise FlowBackendError(
        "No editor found. Set the VISUAL or EDITOR environment variable."
    )
