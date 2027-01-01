from __future__ import annotations

import subprocess
from collections.abc import Mapping
from dataclasses import replace
from datetime import date
from pathlib import Path

from tui.contracts import (
    FlowBackendError,
    IssueDetail,
    IssueSummary,
    ProjectSnapshot,
)

from .helpers import (
    EDITABLE_FIELDS,
    editor_command,
    format_frontmatter,
    get_date,
    issue_path,
    list_mdfiles,
    load_config,
    open_path_external,
    parse_issue_document,
    require_flow_root,
)


class LocalFlowBackend:
    """Filesystem-backed FlowBackend reading issues from `<root>/.flow/issues/`."""

    def __init__(self, root: str | Path) -> None:
        self.root = require_flow_root(root)

    def load_project(self) -> ProjectSnapshot:
        require_flow_root(self.root)
        config = load_config(self.root)
        issues: list[IssueSummary] = []
        for path in list_mdfiles(self.root):
            try:
                raw = path.read_text(encoding="utf-8")
            except OSError as error:
                raise FlowBackendError(f"Could not read {path.name}: {error}") from error
            issues.append(parse_issue_document(path, raw).summary)
        return ProjectSnapshot(config=config, issues=tuple(issues))

    def load_issue(self, issue_id: str) -> IssueDetail:
        path = self._existing_issue_path(issue_id)
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as error:
            raise FlowBackendError(f"Could not read {path.name}: {error}") from error
        return parse_issue_document(path, raw)

    def open_issue(self, issue_id: str) -> None:
        open_path_external(self._existing_issue_path(issue_id))

    def edit_issue(self, issue_id: str) -> None:
        path = self._existing_issue_path(issue_id)
        command = editor_command()
        try:
            subprocess.run([*command, str(path)], check=True)
        except FileNotFoundError as error:
            raise FlowBackendError(f"Editor not found: {command[0]}") from error
        except subprocess.CalledProcessError as error:
            raise FlowBackendError(
                f"Editor exited with status {error.returncode}"
            ) from error

    def update_issue(
        self,
        issue_id: str,
        changes: Mapping[str, str | date | None],
    ) -> IssueSummary:
        path = self._existing_issue_path(issue_id)
        detail = self.load_issue(issue_id)
        updates: dict[str, object] = {}
        for field, value in changes.items():
            if field not in EDITABLE_FIELDS:
                raise FlowBackendError(f"Unsupported issue field: {field}")
            if field == "due":
                if value is not None and not isinstance(value, date):
                    raise FlowBackendError(f"Invalid due date: {value!r}")
                updates[field] = value
            else:
                if not isinstance(value, str) or not value.strip():
                    raise FlowBackendError(f"Invalid {field}: {value!r}")
                updates[field] = value.strip()
        updates["updated"] = get_date()
        updated = replace(detail.summary, **updates)
        body = detail.markdown
        content = f"{format_frontmatter(updated)}\n{body}" if body else format_frontmatter(updated)
        try:
            path.write_text(content, encoding="utf-8")
        except OSError as error:
            raise FlowBackendError(f"Could not update {path.name}: {error}") from error
        return updated

    def _existing_issue_path(self, issue_id: str) -> Path:
        require_flow_root(self.root)
        path = issue_path(self.root, issue_id)
        if not path.is_file():
            raise FlowBackendError(f"Issue not found: {issue_id}")
        return path
