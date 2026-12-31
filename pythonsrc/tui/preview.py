from __future__ import annotations

import atexit
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import replace
from datetime import date
from pathlib import Path

from .app import FlowTUI
from .contracts import (
    FlowBackendError,
    IssueDetail,
    IssueSummary,
    ProjectConfig,
    ProjectSnapshot,
)


class PreviewBackend:
    """In-memory sample data for previewing the frontend without a backend."""

    def __init__(self) -> None:
        self._config = ProjectConfig(
            project="Flow State",
            author="Prasad Raju G",
            repo_url="https://github.com/iamprasadraju/FlowState",
        )
        self._issues = (
            IssueDetail(
                summary=IssueSummary(
                    id="1",
                    title="Design the Flow State workbench",
                    state="open",
                    priority="p1",
                    type="feature",
                    link="https://github.com/iamprasadraju/FlowState/issues/1",
                    tags=("tui", "design"),
                    date=date(2026, 12, 30),
                    updated=date(2026, 12, 30),
                    due=date(2027, 1, 15),
                ),
                markdown="""## Overview

The workbench brings project context, issue browsing, and Markdown reading
into a single terminal screen.

| Region | Purpose |
| --- | --- |
| Top strip | Project metadata and filters |
| Left pane | Work items table |
| Right pane | Issue metadata and section tabs |

> The list selects; the detail pane reads.

## Tasks

- [x] Config and info panels
- [x] Clickable issue list
- [ ] Backend wiring

## Research

- Keep project metadata visible above the workspace.
- Make every issue reachable with a mouse click or the keyboard.
- Render each issue's Markdown sections without leaving the TUI.

## Notes

Each issue follows the default template sections.

## References

- [Flow State repository](https://github.com/iamprasadraju/FlowState)
""",
            ),
            IssueDetail(
                summary=IssueSummary(
                    id="2",
                    title="Render Markdown issue bodies",
                    state="in-progress",
                    priority="p2",
                    type="fix",
                    link="https://github.com/iamprasadraju/FlowState/issues/2",
                    tags=("markdown", "tui"),
                    date=date(2026, 12, 29),
                    updated=date(2026, 12, 30),
                    due=date(2027, 1, 10),
                ),
                markdown="""## Overview

Issue bodies use GitHub-flavored Markdown. The issue pane should render each
default template section in its own tab.

## Tasks

1. Headings, paragraphs, and inline `code`
2. Bullet and numbered lists
3. Fenced code blocks
4. Tables, quotes, and links

## Research

```python
snapshot = backend.load_project()
detail = backend.load_issue(snapshot.issues[0].id)
```

Selecting another issue should replace the document and reset the scroll
position to the top.

## Notes

Shared Markdown rendering stays consistent between section tabs and the
readme overlay.

## References

- [GitHub Flavored Markdown](https://github.github.com/gfm/)
""",
            ),
            IssueDetail(
                summary=IssueSummary(
                    id="3",
                    title="Draft release checklist",
                    state="open",
                    priority="p3",
                    type="study",
                    link="https://github.com/iamprasadraju/FlowState/issues/3",
                    tags=("release",),
                    date=date(2026, 12, 28),
                ),
                markdown="""## Overview

## Tasks

## Research

## Notes

## References
""",
            ),
        )
        self._details = {detail.summary.id: detail for detail in self._issues}
        self._preview_dir: Path | None = None
        self._preview_paths: dict[str, Path] = {}
        self.opened: list[str] = []
        self.edited: list[str] = []

    def load_project(self) -> ProjectSnapshot:
        return ProjectSnapshot(
            config=self._config,
            issues=tuple(detail.summary for detail in self._issues),
        )

    def load_issue(self, issue_id: str) -> IssueDetail:
        try:
            return self._details[issue_id]
        except KeyError as error:
            raise FlowBackendError(f"Issue not found: {issue_id}") from error

    def open_issue(self, issue_id: str) -> None:
        self.opened.append(issue_id)
        path = self._preview_path(issue_id)
        if sys.platform == "darwin":
            command = ["open", str(path)]
        elif os.name == "nt":
            os.startfile(path)
            return
        else:
            command = ["xdg-open", str(path)]
        try:
            subprocess.run(command, check=True)
        except FileNotFoundError as error:
            raise FlowBackendError(f"Viewer not found: {command[0]}") from error
        except subprocess.CalledProcessError as error:
            raise FlowBackendError(
                f"Viewer exited with status {error.returncode}"
            ) from error

    def edit_issue(self, issue_id: str) -> None:
        self.edited.append(issue_id)
        detail = self._details.get(issue_id)
        if detail is None:
            raise FlowBackendError(f"Issue not found: {issue_id}")
        path = self._preview_path(issue_id)
        command = self._editor_command()
        try:
            subprocess.run([*command, str(path)], check=True)
        except FileNotFoundError as error:
            raise FlowBackendError(f"Editor not found: {command[0]}") from error
        except subprocess.CalledProcessError as error:
            raise FlowBackendError(
                f"Editor exited with status {error.returncode}"
            ) from error

        markdown = path.read_text(encoding="utf-8")
        self._details[issue_id] = IssueDetail(detail.summary, markdown)
        self._issues = tuple(
            self._details[issue.summary.id] for issue in self._issues
        )

    def update_issue(
        self,
        issue_id: str,
        changes: Mapping[str, str | date | None],
    ) -> IssueSummary:
        detail = self._details.get(issue_id)
        if detail is None:
            raise FlowBackendError(f"Issue not found: {issue_id}")
        updates: dict[str, object] = {}
        for field, value in changes.items():
            if field in ("state", "priority", "type"):
                if not isinstance(value, str) or not value.strip():
                    raise FlowBackendError(f"Invalid {field}: {value!r}")
                updates[field] = value.strip()
            elif field == "due":
                if value is not None and not isinstance(value, date):
                    raise FlowBackendError(f"Invalid due date: {value!r}")
                updates[field] = value
            else:
                raise FlowBackendError(f"Unsupported issue field: {field}")
        updated = replace(detail.summary, **updates)
        self._details[issue_id] = IssueDetail(updated, detail.markdown)
        self._issues = tuple(
            self._details[issue.summary.id] for issue in self._issues
        )
        return updated

    def _preview_path(self, issue_id: str) -> Path:
        detail = self._details.get(issue_id)
        if detail is None:
            raise FlowBackendError(f"Issue not found: {issue_id}")
        path = self._preview_paths.get(issue_id)
        if path is not None and path.exists():
            return path
        if self._preview_dir is None:
            self._preview_dir = Path(
                tempfile.mkdtemp(prefix="flow-tui-preview-")
            )
            atexit.register(
                shutil.rmtree,
                self._preview_dir,
                ignore_errors=True,
            )
        safe_id = issue_id.replace("/", "_").replace("\\", "_")
        path = self._preview_dir / f"{safe_id}.md"
        path.write_text(detail.markdown, encoding="utf-8")
        self._preview_paths[issue_id] = path
        return path

    @staticmethod
    def _editor_command() -> list[str]:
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


def main() -> None:
    FlowTUI(PreviewBackend()).run()


if __name__ == "__main__":
    main()
