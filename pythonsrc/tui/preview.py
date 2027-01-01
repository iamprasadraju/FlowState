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
from datetime import date, timedelta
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
        today = date.today()
        repo = self._config.repo_url.rstrip("/")

        def make_issue(
            issue_id: str,
            title: str,
            *,
            state: str,
            priority: str,
            issue_type: str,
            tags: tuple[str, ...],
            created_offset: int,
            updated_offset: int,
            due_offset: int | None,
            overview: str,
            tasks: str = "- [ ] Review scope\n- [ ] Verify changes",
        ) -> IssueDetail:
            due = today + timedelta(days=due_offset) if due_offset is not None else None
            return IssueDetail(
                summary=IssueSummary(
                    id=issue_id,
                    title=title,
                    state=state,
                    priority=priority,
                    type=issue_type,
                    link=f"{repo}/issues/{issue_id}",
                    tags=tags,
                    date=today + timedelta(days=created_offset),
                    updated=today + timedelta(days=updated_offset),
                    due=due,
                ),
                markdown=(
                    f"## Overview\n\n{overview}\n\n"
                    f"## Tasks\n\n{tasks}\n\n"
                    f"## Research\n\nNotes for issue #{issue_id}.\n\n"
                    f"## Notes\n\nPriority `{priority}`, type `{issue_type}`, state `{state}`.\n\n"
                    f"## References\n\n- [Flow State repository]({repo})\n"
                ),
            )

        self._issues = (
            make_issue(
                "1",
                "Design the Flow State workbench",
                state="open",
                priority="p1",
                issue_type="feature",
                tags=("tui", "design"),
                created_offset=-14,
                updated_offset=-1,
                due_offset=14,
                overview="Unify project context, issue browsing, and Markdown reading in one terminal screen.",
                tasks="- [x] Config and info panels\n- [x] Clickable issue list\n- [ ] Backend wiring",
            ),
            make_issue(
                "2",
                "Render Markdown issue bodies",
                state="in-progress",
                priority="p2",
                issue_type="fix",
                tags=("markdown", "tui"),
                created_offset=-12,
                updated_offset=-2,
                due_offset=9,
                overview="Render GitHub-flavored Markdown consistently across section tabs and the readme overlay.",
                tasks="- [x] Headings and inline code\n- [x] Lists and tables\n- [ ] Check long code blocks",
            ),
            make_issue(
                "3",
                "Draft release checklist",
                state="open",
                priority="p3",
                issue_type="study",
                tags=("release",),
                created_offset=-10,
                updated_offset=-5,
                due_offset=None,
                overview="Capture pre-release checks, packaging steps, and smoke tests before tagging.",
            ),
            make_issue(
                "4",
                "Fix crash when due date is invalid",
                state="open",
                priority="p1",
                issue_type="fix",
                tags=("bug", "validation"),
                created_offset=-6,
                updated_offset=0,
                due_offset=-4,
                overview="Handle malformed frontmatter due dates gracefully without aborting project load.",
            ),
            make_issue(
                "5",
                "Keyboard tab navigation polish",
                state="in-progress",
                priority="p2",
                issue_type="feature",
                tags=("keyboard", "ux"),
                created_offset=-8,
                updated_offset=0,
                due_offset=2,
                overview="Allow jumping directly to issue tabs and switching sections with left/right arrows.",
            ),
            make_issue(
                "6",
                "Investigate slow startup on large repos",
                state="open",
                priority="p1",
                issue_type="study",
                tags=("perf", "cli"),
                created_offset=-9,
                updated_offset=-1,
                due_offset=0,
                overview="Profile snapshot loading and frontmatter parsing when there are 500+ issues.",
            ),
            make_issue(
                "7",
                "Color contrast audit for dark themes",
                state="closed",
                priority="p3",
                issue_type="study",
                tags=("theme", "a11y"),
                created_offset=-20,
                updated_offset=-3,
                due_offset=4,
                overview="Check foreground readability across muted red, orange, and green urgency rows.",
            ),
            make_issue(
                "8",
                "Add CSV export command",
                state="open",
                priority="p2",
                issue_type="feature",
                tags=("cli", "export"),
                created_offset=-7,
                updated_offset=-2,
                due_offset=21,
                overview="Support exporting filtered issue summaries to CSV for reporting.",
            ),
            make_issue(
                "9",
                "Fix duplicate tag rendering in Details",
                state="closed",
                priority="p2",
                issue_type="fix",
                tags=("ui", "tags"),
                created_offset=-15,
                updated_offset=-4,
                due_offset=6,
                overview="Deduplicate repeated tags when normalizing issue summaries.",
            ),
            make_issue(
                "10",
                "Support recurring reminder templates",
                state="open",
                priority="p3",
                issue_type="feature",
                tags=("templates", "workflow"),
                created_offset=-11,
                updated_offset=-3,
                due_offset=30,
                overview="Let projects define reusable issue templates for weekly triage and reviews.",
            ),
            make_issue(
                "11",
                "Patch editor suspend fallback on tmux",
                state="in-progress",
                priority="p1",
                issue_type="fix",
                tags=("editor", "terminal"),
                created_offset=-5,
                updated_offset=0,
                due_offset=-1,
                overview="Restore terminal state cleanly after closing external editor inside tmux.",
            ),
            make_issue(
                "12",
                "Document FlowBackend protocol contract",
                state="open",
                priority="p3",
                issue_type="study",
                tags=("docs", "api"),
                created_offset=-18,
                updated_offset=-6,
                due_offset=45,
                overview="Clarify error handling, caching, and thread-safety expectations for backends.",
            ),
            make_issue(
                "13",
                "Filter issues by missing due date",
                state="open",
                priority="p2",
                issue_type="feature",
                tags=("filters", "ux"),
                created_offset=-13,
                updated_offset=-5,
                due_offset=16,
                overview="Add a quick toggle or option to list unscheduled backlog issues.",
            ),
            make_issue(
                "14",
                "Fix sort stability for equal due dates",
                state="closed",
                priority="p2",
                issue_type="fix",
                tags=("sorting", "bug"),
                created_offset=-16,
                updated_offset=-2,
                due_offset=7,
                overview="Ensure issues sharing a due date keep deterministic order by ID.",
            ),
            make_issue(
                "15",
                "Add quick-copy shortcut for issue link",
                state="open",
                priority="p3",
                issue_type="feature",
                tags=("clipboard", "links"),
                created_offset=-4,
                updated_offset=-1,
                due_offset=11,
                overview="Copy the auto-generated issue URL to the system clipboard with one key.",
            ),
            make_issue(
                "16",
                "Evaluate SQLite index for full-text search",
                state="open",
                priority="p2",
                issue_type="study",
                tags=("search", "storage"),
                created_offset=-19,
                updated_offset=-7,
                due_offset=60,
                overview="Compare in-memory fuzzy matching against FTS5 for large multi-year projects.",
            ),
            make_issue(
                "17",
                "Fix clock overlay timer notice on quit",
                state="closed",
                priority="p3",
                issue_type="fix",
                tags=("clock", "bug"),
                created_offset=-17,
                updated_offset=-4,
                due_offset=15,
                overview="Cancel active countdown notification timers cleanly during app shutdown.",
            ),
            make_issue(
                "18",
                "Persist last selected sort order",
                state="open",
                priority="p3",
                issue_type="feature",
                tags=("config", "ux"),
                created_offset=-3,
                updated_offset=-1,
                due_offset=90,
                overview="Store preferred filter sort mode in user config across restarts.",
            ),
            make_issue(
                "19",
                "Explore GitHub PR status badges",
                state="open",
                priority="p3",
                issue_type="study",
                tags=("github", "research"),
                created_offset=-2,
                updated_offset=-2,
                due_offset=None,
                overview="Research lightweight ways to display linked PR review state without blocking startup.",
            ),
            make_issue(
                "20",
                "Clean up archived milestone notes",
                state="closed",
                priority="p3",
                issue_type="study",
                tags=("cleanup", "docs"),
                created_offset=-30,
                updated_offset=-10,
                due_offset=None,
                overview="Archive obsolete planning notes once the next release branch is cut.",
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
