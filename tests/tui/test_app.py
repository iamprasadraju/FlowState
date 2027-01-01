from __future__ import annotations

import os
import shlex
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from textual.containers import Vertical, VerticalScroll
from textual.widgets import Button, Footer, Header, Input, Markdown, Select, Static, TabbedContent
from textual.widgets._tabbed_content import ContentTabs

from tui.app import FlowTUI
from tui.confirm import ConfirmDialog
from tui.contracts import (
    FlowBackendError,
    IssueDetail,
    IssueSummary,
    ProjectConfig,
    ProjectSnapshot,
)
from tui.layout import Workspace
from tui.preview import PreviewBackend
from tui.readme import ReadmeOverlay
from tui.widgets import (
    ALL_FILTER,
    DUE_ROW_BACKGROUNDS,
    DUE_ROW_BACKGROUNDS_LIGHT,
    EXACT_GREEN,
    EXACT_RED,
    ORANGE,
    PRIORITY_STYLES_LIGHT,
    STATE_STYLES_LIGHT,
    TYPE_STYLES,
    TYPE_STYLES_LIGHT,
    DetailField,
    DetailSelect,
    FilterBar,
    FilterStatic,
    IssueDetailsPane,
    IssueTable,
    IssueTablePane,
    due_sort_key,
    due_urgency,
)

CONFIG = ProjectConfig(
    project="Flow State",
    author="Prasad Raju G",
    repo_url="https://github.com/iamprasadraju/FlowState",
)


def long_body(title: str) -> str:
    paragraphs = "\n\n".join(
        f"Paragraph {index} for {title}." for index in range(1, 26)
    )
    return f"# {title}\n\n{paragraphs}"


ALPHA = IssueSummary(
    id="a",
    title="Alpha",
    state="open",
    priority="p1",
    type="fix",
    link="https://github.com/iamprasadraju/FlowState/issues/1",
    tags=("ui", "triage"),
    date=date(2026, 1, 1),
    updated=date(2026, 1, 5),
    due=date(2026, 1, 10),
)
BETA = IssueSummary(
    id="b",
    title="Beta",
    state="in-progress",
    priority="p2",
    type="feature",
    date=date(2026, 1, 2),
    updated=date(2026, 1, 6),
    due=date(2026, 1, 11),
)
GAMMA = IssueSummary(
    id="c",
    title="Gamma",
    state="done",
    priority="p3",
    type="study",
    date=date(2026, 1, 3),
)


class FakeBackend:
    def __init__(self) -> None:
        self.config = CONFIG
        self.summaries: list[IssueSummary] = [ALPHA, BETA, GAMMA]
        self.details: dict[str, IssueDetail] = {
            "a": IssueDetail(ALPHA, long_body("Alpha")),
            "b": IssueDetail(BETA, long_body("Beta")),
            "c": IssueDetail(GAMMA, ""),
        }
        self.project_error: Exception | None = None
        self.issue_errors: dict[str, Exception] = {}
        self.open_error: Exception | None = None
        self.edit_error: Exception | None = None
        self.update_error: Exception | None = None
        self.on_edit: Callable[[str], None] | None = None
        self.gates: dict[str, threading.Event] = {}
        self.entered: dict[str, threading.Event] = {}
        self.load_project_calls = 0
        self.load_issue_calls: list[str] = []
        self.open_issue_calls: list[str] = []
        self.edit_issue_calls: list[str] = []
        self.update_issue_calls: list[tuple[str, dict[str, str | date | None]]] = []

    def load_project(self) -> ProjectSnapshot:
        self.load_project_calls += 1
        if self.project_error is not None:
            raise self.project_error
        return ProjectSnapshot(self.config, tuple(self.summaries))

    def load_issue(self, issue_id: str) -> IssueDetail:
        self.load_issue_calls.append(issue_id)
        self.entered.setdefault(issue_id, threading.Event()).set()
        gate = self.gates.get(issue_id)
        if gate is not None and not gate.wait(timeout=5):
            raise FlowBackendError(f"Timed out waiting to load {issue_id}")
        error = self.issue_errors.get(issue_id)
        if error is not None:
            raise error
        return self.details[issue_id]

    def open_issue(self, issue_id: str) -> None:
        self.open_issue_calls.append(issue_id)
        if self.open_error is not None:
            raise self.open_error

    def edit_issue(self, issue_id: str) -> None:
        self.edit_issue_calls.append(issue_id)
        if self.edit_error is not None:
            raise self.edit_error
        if self.on_edit is not None:
            self.on_edit(issue_id)

    def update_issue(
        self,
        issue_id: str,
        changes: Mapping[str, str | date | None],
    ) -> IssueSummary:
        self.update_issue_calls.append((issue_id, dict(changes)))
        if self.update_error is not None:
            raise self.update_error
        detail = self.details[issue_id]
        summary = detail.summary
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
        updated = replace(summary, **updates)
        self.details[issue_id] = IssueDetail(updated, detail.markdown)
        self.summaries = [
            updated if item.id == issue_id else item for item in self.summaries
        ]
        return updated


async def wait_for(pilot, predicate, *, message: str = "condition", timeout: float = 2.0) -> object:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            await pilot.pause()
            return result
        await pilot.pause(0.01)
    raise AssertionError(f"Timed out waiting for {message}")


def visible_ids(app: FlowTUI) -> list[str]:
    return [issue.id for issue in app.visible_issues]


def is_ready(app: FlowTUI, issue_id: str) -> bool:
    return app.selected_issue_id == issue_id and app.status == "Ready"


def overlay_for(app: FlowTUI, issue_id: str | None = None) -> ReadmeOverlay | None:
    screen = app.screen
    if not isinstance(screen, ReadmeOverlay):
        return None
    if issue_id is not None and screen.issue_id != issue_id:
        return None
    return screen


def confirm_for(app: FlowTUI) -> ConfirmDialog | None:
    screen = app.screen
    return screen if isinstance(screen, ConfirmDialog) else None


async def answer_confirmation(
    pilot,
    app: FlowTUI,
    *,
    key: str = "y",
    timeout: float = 2.0,
) -> tuple[str, str]:
    dialog = await wait_for(
        pilot,
        lambda: confirm_for(app),
        message="confirmation dialog",
        timeout=timeout,
    )
    title = str(dialog.query_one("#confirm-title", Static).content)
    message = str(dialog.query_one("#confirm-message", Static).content)
    if key == "click":
        await pilot.click("#confirm-ok")
    else:
        await pilot.press(key)
    await wait_for(
        pilot,
        lambda: confirm_for(app) is None,
        message="confirmation closed",
        timeout=timeout,
    )
    return title, message


def column_labels(table: IssueTable) -> list[str]:
    return [column.label.plain for column in table.columns.values()]


def select_values(select: Select) -> list[str]:
    return [value for _, value in select._options]


class FlowTUITestCase(unittest.IsolatedAsyncioTestCase):
    async def test_initial_load_shows_details_only_without_loading_body(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")

            self.assertEqual(app.status, "Ready")
            self.assertEqual(visible_ids(app), ["a", "b", "c"])
            project_field = app.query_one("#filter-project", FilterStatic)
            self.assertEqual(project_field.value, "Flow State")
            state_filter = app.query_one("#filter-state", Select)
            priority_filter = app.query_one("#filter-priority", Select)
            type_filter = app.query_one("#filter-type", Select)
            sort_filter = app.query_one("#filter-sort", Select)
            query_input = app.query_one("#filter-query", Input)
            self.assertEqual(state_filter.value, ALL_FILTER)
            self.assertEqual(priority_filter.value, ALL_FILTER)
            self.assertEqual(type_filter.value, ALL_FILTER)
            self.assertEqual(sort_filter.value, "default")
            self.assertEqual(query_input.value, "")
            self.assertEqual(state_filter.border_title, "Status")
            self.assertEqual(state_filter.border_subtitle, "(u)")
            self.assertEqual(priority_filter.border_subtitle, "(p)")
            self.assertEqual(type_filter.border_title, "Type")
            self.assertEqual(type_filter.border_subtitle, "(t)")
            self.assertEqual(
                select_values(type_filter),
                [ALL_FILTER, "fix", "feature", "study"],
            )
            self.assertEqual(query_input.border_subtitle, "(s)")
            self.assertEqual(sort_filter.border_subtitle, "(f)")
            self.assertEqual(
                str(app.query_one("#filter-reset", Button).label),
                "Reset",
            )
            self.assertEqual(len(app.query("#filter-search")), 0)
            self.assertEqual(
                [binding.action for binding in app._bindings.shown_keys],
                ["open_clock", "refresh", "quit"],
            )
            self.assertEqual(len(app.query("#filter-tag")), 0)
            self.assertEqual(len(app.query("#filter-date-from")), 0)
            self.assertEqual(len(app.query("#filter-date-until")), 0)
            self.assertEqual(len(app.query(TabbedContent)), 1)
            self.assertEqual(len(app.query("#tabs")), 0)

            table = app.query_one(IssueTable)
            self.assertTrue(table.display)
            self.assertEqual(table.row_count, 3)
            self.assertEqual(table.cursor_row, 0)
            self.assertEqual(table.header_height, 1)
            self.assertFalse(
                table.get_component_styles("datatable--cursor").text_style.bold
            )
            self.assertEqual(
                table.get_row_height(next(iter(table.rows))),
                1,
            )
            self.assertEqual(
                column_labels(table),
                ["Issue ID", "Status", "Priority", "Type", "Due date", "Summary"],
            )
            self.assertEqual(table.get_row_at(0)[3].plain, "fix")
            self.assertEqual(table.get_row_at(0)[4].plain, "2026-01-10")
            self.assertIs(app.focused, table)

            table_pane = app.query_one(IssueTablePane)
            self.assertEqual(table_pane.border_title, "All Issues")
            self.assertEqual(table_pane.border_subtitle, "3 issues · Ready (a)")

            details_pane = app.query_one(IssueDetailsPane)
            self.assertEqual(details_pane.border_title, "Issue")
            self.assertEqual(details_pane.border_subtitle, "(i)")
            self.assertIsNotNone(details_pane.current_summary)
            self.assertEqual(details_pane.current_summary.id, "a")
            self.assertEqual(
                details_pane.values,
                {
                    "Summary": "Alpha",
                    "Issue ID": "a",
                    "Status": "open",
                    "Priority": "p1",
                    "Type": "fix",
                    "Tags": "ui, triage",
                    "Author": "Prasad Raju G",
                    "Created on": "2026-01-01",
                    "Last Update": "2026-01-05",
                    "Due date": "2026-01-10",
                    "Repository": "https://github.com/iamprasadraju/FlowState",
                    "Issue link": "https://github.com/iamprasadraju/FlowState/issues/a",
                },
            )
            self.assertEqual(len(app.query("#detail-project")), 0)
            self.assertEqual(app.query_one("#detail-issue-id", DetailField).value, "a")
            self.assertEqual(app.query_one("#detail-status", Select).value, "open")
            self.assertEqual(app.query_one("#detail-priority", Select).value, "p1")
            type_select = app.query_one("#detail-type", Select)
            self.assertEqual(type_select.border_title, "Type")
            self.assertEqual(type_select.value, "fix")
            self.assertEqual(
                select_values(type_select),
                ["fix", "feature", "study"],
            )
            self.assertEqual(app.query_one("#detail-due", Input).value, "2026-01-10")
            self.assertEqual(
                app.query_one("#detail-tags", DetailField).value,
                "ui, triage",
            )
            issue_link = app.query_one("#detail-issue-link", DetailField)
            self.assertEqual(issue_link.border_title, "Issue link")
            self.assertTrue(issue_link.has_class("detail-readonly"))
            self.assertTrue(issue_link.has_class("detail-link"))
            self.assertEqual(
                issue_link.value,
                "https://github.com/iamprasadraju/FlowState/issues/a",
            )
            repository_link = app.query_one("#detail-repository", DetailField)
            self.assertTrue(repository_link.has_class("detail-link"))
            opened_links: list[str] = []
            app.open_url = lambda url, *, new_tab=True: opened_links.append(url)
            await pilot.click("#detail-issue-link")
            await pilot.click("#detail-repository")
            self.assertEqual(
                opened_links,
                [
                    "https://github.com/iamprasadraju/FlowState/issues/a",
                    CONFIG.repo_url,
                ],
            )
            self.assertEqual(app.query_one("#detail-created", DetailField).value, "2026-01-01")
            self.assertEqual(app.query_one("#detail-updated", DetailField).value, "2026-01-05")
            self.assertTrue(app.query_one("#details-scroll", VerticalScroll).display)
            self.assertFalse(app.query_one("#details-placeholder", Static).display)
            self.assertEqual(backend.load_issue_calls, [])
            self.assertIsNone(overlay_for(app))

            filters = app.query_one(FilterBar)
            header = app.query_one(Header)
            workspace = app.query_one(Workspace)
            footer = app.query_one(Footer)
            row_primary = app.query_one("#filter-row-primary")
            row_secondary = app.query_one("#filter-row-secondary")
            primary = [
                app.query_one(selector)
                for selector in (
                    "#filter-project",
                    "#filter-state",
                    "#filter-priority",
                    "#filter-type",
                )
            ]
            secondary = [
                app.query_one(selector)
                for selector in (
                    "#filter-query",
                    "#filter-sort",
                    "#filter-reset",
                )
            ]

            self.assertLessEqual(header.region.y + header.region.height, filters.region.y)
            self.assertLessEqual(filters.region.y + filters.region.height, workspace.region.y)
            self.assertLess(
                row_primary.region.y + row_primary.region.height,
                row_secondary.region.y,
            )
            self.assertTrue(all(left.region.x < right.region.x for left, right in zip(primary, primary[1:])))
            self.assertTrue(all(left.region.x < right.region.x for left, right in zip(secondary, secondary[1:])))
            theme_shortcut = app.query_one("#footer-theme")
            palette_shortcut = app.query_one("#footer-palette")
            footer_midpoint = footer.region.x + footer.region.width // 2
            self.assertGreater(theme_shortcut.region.x, footer_midpoint)
            self.assertGreater(palette_shortcut.region.x, footer_midpoint)
            self.assertLess(
                theme_shortcut.region.x + theme_shortcut.region.width,
                palette_shortcut.region.x + 1,
            )
            self.assertLess(
                table_pane.region.x + table_pane.region.width,
                details_pane.region.x,
            )
            self.assertLessEqual(workspace.region.y + workspace.region.height, footer.region.y)

    async def test_clicking_issue_updates_details_and_opens_readme_overlay(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")

            await pilot.click(IssueTable, offset=(2, 2))
            overlay = await wait_for(
                pilot,
                lambda: overlay_for(app, "b"),
                message="Beta overlay",
            )
            markdown = overlay.query_one("#readme-markdown", Markdown)
            await wait_for(
                pilot,
                lambda: markdown.source == backend.details["b"].markdown
                and len(markdown.query("MarkdownH1")) == 1,
                message="Beta Markdown rendered",
            )

            self.assertEqual(visible_ids(app), ["a", "b", "c"])
            self.assertEqual(app.query_one(IssueTable).cursor_row, 1)
            self.assertEqual(
                app.query_one(IssueDetailsPane).values["Summary"],
                "Beta",
            )
            self.assertEqual(
                app.query_one(IssueDetailsPane).values["Status"],
                "in-progress",
            )
            self.assertEqual(str(overlay.query_one("#readme-title", Static).content), "Beta")
            self.assertEqual(backend.load_issue_calls, ["b"])

            scroll = overlay.query_one("#readme-scroll", VerticalScroll)
            window = overlay.query_one("#readme-window", Vertical)
            self.assertEqual(window.border_subtitle, "Edit (e)")
            self.assertEqual(len(overlay.query("#readme-edit")), 0)
            self.assertEqual(len(overlay.query("#readme-open")), 0)
            scroll.scroll_end(animate=False)
            await pilot.pause()
            self.assertGreater(scroll.scroll_y, 0)

            await pilot.press("escape")
            await wait_for(pilot, lambda: overlay_for(app) is None, message="overlay closed")
            self.assertIs(app.focused, app.query_one(IssueTable))
            self.assertEqual(app.selected_issue_id, "b")
            self.assertEqual(app.query_one(IssueDetailsPane).values["Summary"], "Beta")

            await pilot.click(IssueTable, offset=(2, 2))
            reopened = await wait_for(
                pilot,
                lambda: overlay_for(app, "b"),
                message="cached Beta overlay",
            )
            await wait_for(
                pilot,
                lambda: reopened.query_one("#readme-scroll", VerticalScroll).scroll_y == 0,
                message="overlay scroll reset",
            )
            self.assertEqual(backend.load_issue_calls, ["b"])
            await pilot.press("q")
            await wait_for(pilot, lambda: overlay_for(app) is None, message="q closed overlay")
            self.assertIs(app.focused, app.query_one(IssueTable))

    async def test_keyboard_selection_and_enter_opens_empty_overlay(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")

            await pilot.press("down")
            await wait_for(pilot, lambda: is_ready(app, "b"), message="Beta via keyboard")
            self.assertEqual(app.query_one(IssueDetailsPane).values["Summary"], "Beta")
            self.assertIsNone(overlay_for(app))
            self.assertEqual(backend.load_issue_calls, [])

            await pilot.press("down")
            await wait_for(pilot, lambda: is_ready(app, "c"), message="Gamma via keyboard")
            self.assertEqual(app.query_one(IssueDetailsPane).values["Status"], "done")
            self.assertEqual(app.query_one(IssueDetailsPane).values["Priority"], "p3")
            self.assertEqual(app.query_one(IssueDetailsPane).values["Tags"], "—")
            self.assertIsNone(overlay_for(app))

            await pilot.press("enter")
            overlay = await wait_for(
                pilot,
                lambda: overlay_for(app, "c"),
                message="Gamma overlay",
            )
            await wait_for(
                pilot,
                lambda: "This issue has no content yet."
                in str(overlay.query_one("#readme-placeholder", Static).content),
                message="empty body state",
            )
            self.assertFalse(overlay.query_one("#readme-markdown", Markdown).display)
            self.assertTrue(overlay.query_one("#readme-placeholder", Static).display)
            self.assertEqual(backend.load_issue_calls, ["c"])

            await pilot.press("q")
            await wait_for(pilot, lambda: overlay_for(app) is None, message="overlay closed")
            self.assertIs(app.focused, app.query_one(IssueTable))

            await pilot.press("enter")
            await wait_for(pilot, lambda: overlay_for(app, "c"), message="cached Gamma overlay")
            self.assertEqual(backend.load_issue_calls, ["c"])
            await pilot.press("escape")

    async def test_filters_update_details_and_search_body_preloading(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            table = app.query_one(IssueTable)
            table_pane = app.query_one(IssueTablePane)
            state_filter = app.query_one("#filter-state", Select)
            query_input = app.query_one("#filter-query", Input)

            state_filter.value = "done"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["c"] and is_ready(app, "c"),
                message="state filter",
            )
            self.assertEqual(table.row_count, 1)
            self.assertEqual(table.cursor_row, 0)
            self.assertEqual(table_pane.border_subtitle, "1 of 3 · Ready (a)")
            self.assertEqual(app.query_one(IssueDetailsPane).values["Status"], "done")
            self.assertEqual(backend.load_issue_calls, [])

            state_filter.value = ALL_FILTER
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["a", "b", "c"] and is_ready(app, "c"),
                message="cleared state filter",
            )
            self.assertEqual(table.cursor_row, 2)
            self.assertEqual(backend.load_issue_calls, [])

            query_input.value = "gamma"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["c"] and is_ready(app, "c"),
                message="query matching selected issue",
            )
            self.assertEqual(table.row_count, 1)
            self.assertEqual(table.cursor_row, 0)
            self.assertEqual(backend.load_issue_calls, ["a", "b", "c"])

            query_input.value = "does-not-exist"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == []
                and app.selected_issue_id is None
                and app.status == "Ready",
                message="empty filtered result",
            )
            self.assertEqual(table_pane.border_subtitle, "0 of 3 · Ready (a)")
            self.assertFalse(table.display)
            table_placeholder = app.query_one("#issue-table-placeholder", Static)
            details_placeholder = app.query_one("#details-placeholder", Static)
            self.assertTrue(table_placeholder.display)
            self.assertIn("No issues match these filters", str(table_placeholder.content))
            self.assertTrue(details_placeholder.display)
            self.assertIn("No issues match these filters", str(details_placeholder.content))
            self.assertFalse(app.query_one("#details-scroll", VerticalScroll).display)
            self.assertIsNone(app.query_one(IssueDetailsPane).current_summary)
            self.assertEqual(backend.load_issue_calls, ["a", "b", "c"])

            query_input.value = ""
            await wait_for(pilot, lambda: is_ready(app, "a"), message="restored issues")
            self.assertEqual(visible_ids(app), ["a", "b", "c"])
            self.assertTrue(table.display)
            self.assertEqual(table.row_count, 3)
            self.assertEqual(table.cursor_row, 0)
            self.assertEqual(backend.load_issue_calls, ["a", "b", "c"])

    async def test_reset_button_restores_default_filters(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            state_filter = app.query_one("#filter-state", Select)
            priority_filter = app.query_one("#filter-priority", Select)
            type_filter = app.query_one("#filter-type", Select)
            sort_select = app.query_one("#filter-sort", Select)
            query_input = app.query_one("#filter-query", Input)
            reset_button = app.query_one("#filter-reset", Button)
            self.assertTrue(reset_button.has_class("reset-button"))
            self.assertEqual(len(app.query("#filter-search")), 0)

            state_filter.value = "done"
            priority_filter.value = "p3"
            type_filter.value = "study"
            sort_select.value = "priority"
            query_input.value = "gamma"
            await wait_for(
                pilot,
                lambda: state_filter.value == "done"
                and priority_filter.value == "p3"
                and type_filter.value == "study"
                and sort_select.value == "priority"
                and query_input.value == "gamma"
                and visible_ids(app) == ["c"],
                message="filters applied",
            )

            await pilot.click("#filter-reset")
            await wait_for(
                pilot,
                lambda: state_filter.value == ALL_FILTER
                and priority_filter.value == ALL_FILTER
                and type_filter.value == ALL_FILTER
                and sort_select.value == "default"
                and query_input.value == ""
                and visible_ids(app) == ["a", "b", "c"]
                and is_ready(app, "c")
                and app.focused is app.query_one(IssueTable),
                message="filters reset",
            )
            self.assertFalse(query_input.has_class("-invalid"))

            state_filter.value = "done"
            priority_filter.value = "p3"
            type_filter.value = "study"
            sort_select.value = "priority"
            query_input.value = "gamma"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["c"],
                message="filters reapplied",
            )
            await pilot.press("shift+r")
            await wait_for(
                pilot,
                lambda: state_filter.value == ALL_FILTER
                and priority_filter.value == ALL_FILTER
                and type_filter.value == ALL_FILTER
                and sort_select.value == "default"
                and query_input.value == ""
                and visible_ids(app) == ["a", "b", "c"]
                and is_ready(app, "c")
                and app.focused is app.query_one(IssueTable),
                message="keyboard reset",
            )
            self.assertEqual(
                app.query_one("#filter-reset-frame", Vertical).border_subtitle,
                "(↑r)",
            )

    async def test_fuzzy_search_ranks_ids_tags_summary_and_avoids_noise(self) -> None:
        backend = PreviewBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: app._snapshot_loaded, message="preview load")
            query_input = app.query_one("#filter-query", Input)

            query_input.value = "csv"
            await wait_for(
                pilot,
                lambda: not app._search_preload_running and visible_ids(app) == ["8"],
                message="csv matches only issue 8",
            )

            query_input.value = "tmux"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["11"],
                message="tmux matches only issue 11",
            )

            query_input.value = "tui"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["2", "1"],
                message="tui matches issues 2 and 1 ordered by urgency",
            )

            query_input.value = "bug"
            await wait_for(
                pilot,
                lambda: set(visible_ids(app)) == {"4", "14", "17"},
                message="bug matches tagged issues only",
            )

            query_input.value = "#14"
            await wait_for(
                pilot,
                lambda: visible_ids(app) and visible_ids(app)[0] == "14",
                message="#14 ranks issue 14 first",
            )

            query_input.value = "in progress"
            await wait_for(
                pilot,
                lambda: set(visible_ids(app)) == {"2", "5", "11"},
                message="in progress matches in-progress state",
            )

            query_input.value = "qk mrkr"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == [],
                message="unrelated fuzzy query returns no false positives",
            )

    async def test_fuzzy_search_matches_issue_content_and_reuses_cache(self) -> None:
        backend = FakeBackend()
        backend.details["a"] = IssueDetail(
            ALPHA,
            long_body("Alpha") + "\n\nUnique quokka marker in the body.",
        )
        backend.details["b"] = IssueDetail(BETA, "# Beta\n\nSomething else.")
        backend.details["c"] = IssueDetail(GAMMA, "")
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            query_input = app.query_one("#filter-query", Input)
            self.assertEqual(query_input.border_title, "Search")

            query_input.value = "triage"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["a"] and is_ready(app, "a"),
                message="fuzzy tag search",
            )

            query_input.value = "qk mrkr"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["a"] and is_ready(app, "a"),
                message="fuzzy body search",
            )
            self.assertEqual(backend.load_issue_calls, ["a", "b", "c"])

            query_input.value = "bta"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["b"] and is_ready(app, "b"),
                message="fuzzy title search",
            )
            self.assertEqual(backend.load_issue_calls, ["a", "b", "c"])
            self.assertEqual(app.query_one(IssueDetailsPane).values["Summary"], "Beta")

            await pilot.press("enter")
            overlay = await wait_for(
                pilot,
                lambda: overlay_for(app, "b"),
                message="cached overlay from search",
            )
            await wait_for(
                pilot,
                lambda: overlay.query_one("#readme-markdown", Markdown).source
                == backend.details["b"].markdown,
                message="cached Beta Markdown",
            )
            self.assertEqual(backend.load_issue_calls, ["a", "b", "c"])
            await pilot.press("q")

    async def test_priority_and_sort_filters(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            priority_filter = app.query_one("#filter-priority", Select)
            type_filter = app.query_one("#filter-type", Select)
            sort_select = app.query_one("#filter-sort", Select)
            table = app.query_one(IssueTable)

            priority_filter.value = "p2"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["b"] and is_ready(app, "b"),
                message="priority filter",
            )

            priority_filter.value = ALL_FILTER
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["a", "b", "c"] and is_ready(app, "b"),
                message="cleared priority filter",
            )

            type_filter.value = "feature"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["b"] and is_ready(app, "b"),
                message="type filter",
            )

            type_filter.value = ALL_FILTER
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["a", "b", "c"] and is_ready(app, "b"),
                message="cleared type filter",
            )

            sort_select.value = "date_desc"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["c", "b", "a"] and is_ready(app, "b"),
                message="date descending sort",
            )
            self.assertEqual(table.cursor_row, 1)

            sort_select.value = "priority"
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["a", "b", "c"] and is_ready(app, "b"),
                message="priority sort",
            )
            self.assertEqual(table.cursor_row, 1)
            self.assertEqual(backend.load_issue_calls, [])

    async def test_refresh_preserves_selection_and_details(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            await pilot.press("down")
            await wait_for(pilot, lambda: is_ready(app, "b"), message="Beta selected")

            revised = IssueSummary(
                id="b",
                title="Beta revised",
                state="in-progress",
                priority="p1",
                date=date(2026, 1, 4),
                updated=date(2026, 1, 7),
                due=date(2026, 1, 9),
            )
            backend.summaries[1] = revised
            backend.details["b"] = IssueDetail(revised, "# Beta revised\n\nFresh body.")

            await pilot.press("r")
            await wait_for(pilot, lambda: is_ready(app, "b"), message="refreshed Beta")

            self.assertEqual(app.selected_issue_id, "b")
            self.assertEqual(app.query_one(IssueTable).cursor_row, 0)
            self.assertEqual(
                app.query_one(IssueDetailsPane).values["Summary"],
                "Beta revised",
            )
            self.assertEqual(app.query_one(IssueDetailsPane).values["Priority"], "p1")
            self.assertEqual(
                app.query_one(IssueDetailsPane).values["Created on"],
                "2026-01-04",
            )
            self.assertEqual(
                app.query_one(IssueDetailsPane).values["Last Update"],
                "2026-01-07",
            )
            self.assertEqual(
                app.query_one(IssueDetailsPane).values["Due date"],
                "2026-01-09",
            )
            self.assertEqual(backend.load_project_calls, 2)
            self.assertEqual(backend.load_issue_calls, [])

            await pilot.press("enter")
            overlay = await wait_for(
                pilot,
                lambda: overlay_for(app, "b"),
                message="Beta overlay after refresh",
            )
            await wait_for(
                pilot,
                lambda: overlay.query_one("#readme-markdown", Markdown).source
                == "# Beta revised\n\nFresh body.",
                message="refreshed Markdown",
            )
            self.assertEqual(backend.load_issue_calls, ["b"])
            await pilot.press("q")

    async def test_issue_link_auto_generated_and_uneditable(self) -> None:
        backend = FakeBackend()
        backend.config = replace(
            CONFIG,
            repo_url="https://github.com/iamprasadraju/FlowState/",
        )
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            field = app.query_one("#detail-issue-link", DetailField)
            self.assertEqual(
                field.value,
                "https://github.com/iamprasadraju/FlowState/issues/a",
            )
            self.assertTrue(field.has_class("detail-readonly"))
            self.assertTrue(field.has_class("detail-link"))

            await pilot.press("down")
            await wait_for(pilot, lambda: is_ready(app, "b"), message="Beta selected")
            self.assertEqual(
                field.value,
                "https://github.com/iamprasadraju/FlowState/issues/b",
            )
            self.assertTrue(field.has_class("detail-link"))

            backend.config = replace(CONFIG, repo_url="")
            await pilot.press("r")
            await wait_for(
                pilot,
                lambda: field.value == "—" and is_ready(app, "b"),
                message="empty repo url",
            )
            self.assertFalse(field.has_class("detail-link"))
            self.assertEqual(backend.update_issue_calls, [])

    async def test_details_editable_fields_update_and_validate(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            details = app.query_one(IssueDetailsPane)
            status = app.query_one("#detail-status", Select)
            priority = app.query_one("#detail-priority", Select)
            due = app.query_one("#detail-due", Input)
            self.assertEqual(status.border_title, "Status")
            self.assertEqual(status.border_subtitle, "(↑u)")
            self.assertEqual(priority.border_title, "Priority")
            self.assertEqual(priority.border_subtitle, "(↑p)")
            self.assertEqual(
                app.query_one("#detail-type", Select).border_subtitle,
                "(↑t)",
            )
            self.assertEqual(due.border_title, "Due date")
            self.assertIn("closed", select_values(status))

            status.value = "done"
            dialog = await wait_for(
                pilot,
                lambda: confirm_for(app),
                message="confirmation dialog",
            )
            self.assertEqual(
                str(dialog.query_one("#confirm-ok", Button).label),
                "Yes",
            )
            self.assertEqual(
                str(dialog.query_one("#confirm-cancel", Button).label),
                "No",
            )
            title, message = await answer_confirmation(pilot, app, key="n")
            self.assertEqual(title, "Change status?")
            self.assertEqual(message, "Change status from open to done?")
            await wait_for(
                pilot,
                lambda: status.value == "open"
                and details.values["Status"] == "open"
                and is_ready(app, "a")
                and not status.disabled,
                message="status change cancelled",
            )
            self.assertEqual(backend.update_issue_calls, [])

            status.value = "closed"
            title, message = await answer_confirmation(pilot, app)
            self.assertEqual(title, "Change status?")
            self.assertEqual(message, "Change status from open to closed?")
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls == [("a", {"state": "closed"})]
                and details.values["Status"] == "closed"
                and status.value == "closed"
                and is_ready(app, "a"),
                message="status update",
            )
            self.assertEqual(backend.summaries[0].state, "closed")
            self.assertEqual(backend.load_project_calls, 2)
            self.assertEqual(backend.load_issue_calls, [])

            priority.value = "p3"
            title, message = await answer_confirmation(pilot, app, key="click")
            self.assertEqual(title, "Change priority?")
            self.assertEqual(message, "Change priority from p1 to p3?")
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls[-1] == ("a", {"priority": "p3"})
                and details.values["Priority"] == "p3"
                and priority.value == "p3"
                and is_ready(app, "a"),
                message="priority update",
            )
            self.assertEqual(backend.summaries[0].priority, "p3")

            issue_type = app.query_one("#detail-type", Select)
            issue_type.value = "study"
            title, message = await answer_confirmation(pilot, app, key="n")
            self.assertEqual(title, "Change type?")
            self.assertEqual(message, "Change type from fix to study?")
            await wait_for(
                pilot,
                lambda: issue_type.value == "fix"
                and details.values["Type"] == "fix"
                and is_ready(app, "a"),
                message="type change cancelled",
            )
            self.assertEqual(backend.summaries[0].type, "fix")

            issue_type.value = "study"
            title, message = await answer_confirmation(pilot, app)
            self.assertEqual(title, "Change type?")
            self.assertEqual(message, "Change type from fix to study?")
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls[-1] == ("a", {"type": "study"})
                and details.values["Type"] == "study"
                and issue_type.value == "study"
                and is_ready(app, "a"),
                message="type update",
            )
            self.assertEqual(backend.summaries[0].type, "study")

            due.focus()
            due.value = "2026-02-01"
            await pilot.press("enter")
            title, message = await answer_confirmation(pilot, app, key="n")
            self.assertEqual(title, "Change due date?")
            self.assertEqual(message, "Change due date from 2026-01-10 to 2026-02-01?")
            await wait_for(
                pilot,
                lambda: due.value == "2026-01-10"
                and details.values["Due date"] == "2026-01-10"
                and is_ready(app, "a"),
                message="due change cancelled",
            )
            self.assertEqual(backend.update_issue_calls[-1], ("a", {"type": "study"}))

            due.focus()
            due.value = "2026-02-01"
            await pilot.press("enter")
            title, message = await answer_confirmation(pilot, app)
            self.assertEqual(title, "Change due date?")
            self.assertEqual(message, "Change due date from 2026-01-10 to 2026-02-01?")
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls[-1]
                == ("a", {"due": date(2026, 2, 1)})
                and details.values["Due date"] == "2026-02-01"
                and due.value == "2026-02-01"
                and is_ready(app, "a"),
                message="due update",
            )
            self.assertEqual(backend.summaries[0].due, date(2026, 2, 1))

            calls_before = list(backend.update_issue_calls)
            due.value = "2026-13-40"
            due.focus()
            await pilot.pause()
            await pilot.press("enter")
            await wait_for(
                pilot,
                lambda: app.status == "Invalid due date - use YYYY-MM-DD."
                and due.has_class("-invalid"),
                message="invalid due date",
            )
            self.assertIsNone(confirm_for(app))
            self.assertEqual(backend.update_issue_calls, calls_before)

            due.value = ""
            due.focus()
            await pilot.pause()
            await pilot.press("enter")
            title, message = await answer_confirmation(pilot, app, key="click")
            self.assertEqual(title, "Change due date?")
            self.assertEqual(message, "Change due date from 2026-02-01 to —?")
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls[-1] == ("a", {"due": None})
                and details.values["Due date"] == "—"
                and due.value == ""
                and is_ready(app, "a"),
                message="clear due date",
            )
            self.assertIsNone(backend.summaries[0].due)

    async def test_metadata_options_remain_available_after_update(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            status = app.query_one("#detail-status", Select)
            priority = app.query_one("#detail-priority", Select)
            issue_type = app.query_one("#detail-type", Select)
            filter_state = app.query_one("#filter-state", Select)
            filter_priority = app.query_one("#filter-priority", Select)
            self.assertIn("open", select_values(status))
            self.assertIn("closed", select_values(status))
            self.assertIn("cancelled", select_values(status))
            self.assertIn("in-review", select_values(status))
            self.assertIn("cancelled", select_values(filter_state))
            self.assertIn("in-review", select_values(filter_state))
            self.assertIn("p0", select_values(priority))
            self.assertIn("p0", select_values(filter_priority))
            self.assertIn("p1", select_values(priority))
            self.assertIn("fix", select_values(issue_type))
            self.assertIn("feature", select_values(issue_type))
            self.assertIn("study", select_values(issue_type))

            status.value = "done"
            await answer_confirmation(pilot, app)
            await wait_for(
                pilot,
                lambda: bool(backend.update_issue_calls)
                and backend.update_issue_calls[-1] == ("a", {"state": "done"})
                and status.value == "done"
                and is_ready(app, "a"),
                message="status changed to done",
            )
            self.assertIn("open", select_values(status))
            self.assertIn("open", select_values(filter_state))

            status.value = "open"
            await answer_confirmation(pilot, app)
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls[-1] == ("a", {"state": "open"})
                and status.value == "open"
                and is_ready(app, "a"),
                message="status changed back to open",
            )

            priority.value = "p3"
            await answer_confirmation(pilot, app)
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls[-1] == ("a", {"priority": "p3"})
                and priority.value == "p3"
                and is_ready(app, "a"),
                message="priority changed to p3",
            )
            self.assertIn("p1", select_values(priority))
            self.assertIn("p1", select_values(filter_priority))

            priority.value = "p1"
            await answer_confirmation(pilot, app)
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls[-1] == ("a", {"priority": "p1"})
                and priority.value == "p1"
                and is_ready(app, "a"),
                message="priority changed back to p1",
            )

    async def test_details_update_error_restores_field(self) -> None:
        backend = FakeBackend()
        backend.update_error = FlowBackendError("disk full")
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            details = app.query_one(IssueDetailsPane)
            status = app.query_one("#detail-status", Select)
            status.value = "done"
            await answer_confirmation(pilot, app)
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls == [("a", {"state": "done"})]
                and app.status == "Update failed: disk full"
                and status.value == "open"
                and details.values["Status"] == "open"
                and not status.disabled,
                message="update error rollback",
            )
            self.assertEqual(backend.load_project_calls, 1)
            self.assertEqual(backend.summaries[0].state, "open")

            backend.update_error = None
            priority = app.query_one("#detail-priority", Select)
            priority.value = "p2"
            await answer_confirmation(pilot, app)
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls[-1] == ("a", {"priority": "p2"})
                and details.values["Priority"] == "p2"
                and is_ready(app, "a"),
                message="update after error",
            )

    async def test_empty_issue_list(self) -> None:
        backend = FakeBackend()
        backend.summaries = []
        backend.details = {}
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(
                pilot,
                lambda: app.status == "Ready" and app._snapshot_loaded,
                message="empty project load",
            )

            self.assertEqual(visible_ids(app), [])
            self.assertEqual(app.query_one("#filter-project", FilterStatic).value, "Flow State")
            self.assertEqual(app.query_one(IssueTablePane).border_subtitle, "0 issues · Ready (a)")

            table = app.query_one(IssueTable)
            table_placeholder = app.query_one("#issue-table-placeholder", Static)
            details_placeholder = app.query_one("#details-placeholder", Static)

            self.assertFalse(table.display)
            self.assertEqual(table.row_count, 0)
            self.assertTrue(table_placeholder.display)
            self.assertIn("No issues yet", str(table_placeholder.content))
            self.assertTrue(details_placeholder.display)
            self.assertIn("No issues to display", str(details_placeholder.content))
            self.assertIsNone(app.selected_issue_id)
            self.assertIsNone(app.query_one(IssueDetailsPane).current_summary)
            self.assertEqual(backend.load_issue_calls, [])
            self.assertIsNone(overlay_for(app))

    async def test_startup_error_and_retry(self) -> None:
        backend = FakeBackend()
        backend.project_error = FlowBackendError("config file is unreadable")
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(
                pilot,
                lambda: app.status == "Error - press r",
                message="startup error",
            )

            self.assertEqual(
                app.query_one("#filter-project", FilterStatic).value,
                "Unavailable",
            )
            self.assertEqual(
                app.query_one(IssueTablePane).border_subtitle,
                "Error - press r (a)",
            )
            table_placeholder = app.query_one("#issue-table-placeholder", Static)
            details_placeholder = app.query_one("#details-placeholder", Static)
            self.assertTrue(table_placeholder.display)
            self.assertIn("Could not load issues", str(table_placeholder.content))
            self.assertTrue(details_placeholder.display)
            self.assertTrue(details_placeholder.has_class("error"))
            self.assertIn("config file is unreadable", str(details_placeholder.content))
            self.assertIn("Press r to retry", str(details_placeholder.content))
            self.assertFalse(app.query_one("#details-scroll", VerticalScroll).display)

            backend.project_error = None
            await pilot.press("r")
            await wait_for(pilot, lambda: is_ready(app, "a"), message="retry load")

            self.assertEqual(app.query_one("#filter-project", FilterStatic).value, "Flow State")
            self.assertEqual(app.query_one(IssueTable).row_count, 3)
            self.assertFalse(details_placeholder.display)
            self.assertEqual(app.query_one(IssueDetailsPane).values["Summary"], "Alpha")
            self.assertEqual(backend.load_project_calls, 2)
            self.assertEqual(backend.load_issue_calls, [])

    async def test_overlay_issue_error_and_retry(self) -> None:
        backend = FakeBackend()
        backend.issue_errors["b"] = FlowBackendError("can't read Beta.md")
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            await pilot.press("down")
            await wait_for(pilot, lambda: is_ready(app, "b"), message="Beta selected")
            self.assertEqual(app.query_one(IssueDetailsPane).values["Summary"], "Beta")
            self.assertEqual(backend.load_issue_calls, [])

            await pilot.press("enter")
            overlay = await wait_for(
                pilot,
                lambda: overlay_for(app, "b"),
                message="Beta overlay",
            )
            placeholder = overlay.query_one("#readme-placeholder", Static)
            await wait_for(
                pilot,
                lambda: placeholder.display
                and placeholder.has_class("error")
                and "can't read Beta.md" in str(placeholder.content),
                message="overlay load error",
            )
            self.assertIn("Press r to retry", str(placeholder.content))
            self.assertFalse(overlay.query_one("#readme-markdown", Markdown).display)
            self.assertEqual(backend.load_issue_calls, ["b"])
            self.assertEqual(app.selected_issue_id, "b")
            self.assertEqual(app.query_one(IssueDetailsPane).values["Summary"], "Beta")

            await pilot.press("r")
            await wait_for(
                pilot,
                lambda: backend.load_issue_calls == ["b", "b"],
                message="overlay retry request",
            )
            await wait_for(
                pilot,
                lambda: placeholder.has_class("error"),
                message="retry still failing",
            )

            backend.issue_errors.clear()
            await pilot.press("r")
            markdown = overlay.query_one("#readme-markdown", Markdown)
            await wait_for(
                pilot,
                lambda: markdown.source == backend.details["b"].markdown
                and markdown.display,
                message="overlay retry success",
            )
            self.assertEqual(backend.load_issue_calls, ["b", "b", "b"])
            self.assertFalse(placeholder.display)
            await pilot.press("q")

    async def test_overlay_stale_response_is_cached_after_close(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            backend.entered["b"] = threading.Event()
            backend.gates["b"] = threading.Event()
            try:
                await pilot.press("down")
                await wait_for(pilot, lambda: is_ready(app, "b"), message="Beta selected")
                await pilot.press("enter")
                overlay = await wait_for(
                    pilot,
                    lambda: overlay_for(app, "b"),
                    message="Beta overlay loading",
                )
                await wait_for(
                    pilot,
                    lambda: backend.entered["b"].is_set(),
                    message="Beta request to start",
                )
                self.assertTrue(
                    overlay.query_one("#readme-placeholder", Static).display
                )
                self.assertIn(
                    "Loading readme",
                    str(overlay.query_one("#readme-placeholder", Static).content),
                )

                await pilot.press("q")
                await wait_for(pilot, lambda: overlay_for(app) is None, message="overlay closed")
                backend.gates["b"].set()
                await wait_for(
                    pilot,
                    lambda: "b" in app._issue_details,
                    message="stale detail cached",
                )
                self.assertIsNone(overlay_for(app))
                self.assertIs(app.focused, app.query_one(IssueTable))
                self.assertEqual(backend.load_issue_calls, ["b"])

                await pilot.press("enter")
                reopened = await wait_for(
                    pilot,
                    lambda: overlay_for(app, "b"),
                    message="cached Beta overlay",
                )
                await wait_for(
                    pilot,
                    lambda: reopened.query_one("#readme-markdown", Markdown).source
                    == backend.details["b"].markdown,
                    message="cached Beta Markdown",
                )
                self.assertEqual(backend.load_issue_calls, ["b"])
                await pilot.press("q")
            finally:
                backend.gates["b"].set()

    async def test_overlay_edit_action_refreshes_issue(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            await pilot.press("enter")
            overlay = await wait_for(
                pilot,
                lambda: overlay_for(app, "a"),
                message="Alpha overlay",
            )
            await wait_for(
                pilot,
                lambda: overlay.query_one("#readme-markdown", Markdown).source
                == backend.details["a"].markdown,
                message="Alpha Markdown",
            )

            window = overlay.query_one("#readme-window", Vertical)
            status = overlay.query_one("#readme-action-status", Static)
            self.assertEqual(window.border_subtitle, "Edit (e)")
            self.assertEqual(len(overlay.query("#readme-edit")), 0)
            self.assertEqual(len(overlay.query("#readme-open")), 0)

            revised = IssueSummary(
                id="a",
                title="Alpha revised",
                state="in-progress",
                priority="p0",
                date=date(2026, 1, 1),
                updated=date(2026, 1, 8),
                due=date(2026, 1, 12),
            )

            def apply_edit(issue_id: str) -> None:
                self.assertEqual(issue_id, "a")
                self.assertIs(threading.current_thread(), threading.main_thread())
                backend.summaries[0] = revised
                backend.details["a"] = IssueDetail(
                    revised,
                    "# Alpha revised\n\nFresh body after edit.",
                )

            backend.on_edit = apply_edit
            await pilot.click(
                "#readme-window",
                offset=(window.region.width - 2, window.region.height - 1),
            )
            markdown = overlay.query_one("#readme-markdown", Markdown)
            await wait_for(
                pilot,
                lambda: backend.edit_issue_calls == ["a"]
                and overlay.query_one("#readme-title", Static).content == "Alpha revised"
                and markdown.source == "# Alpha revised\n\nFresh body after edit."
                and "Saved" in str(status.content)
                and not overlay.action_busy,
                message="edit action refresh",
            )
            self.assertEqual(backend.load_project_calls, 2)
            self.assertEqual(backend.load_issue_calls, ["a", "a"])
            self.assertIs(overlay_for(app, "a"), overlay)
            self.assertEqual(app.selected_issue_id, "a")
            self.assertEqual(
                app.query_one(IssueDetailsPane).values["Summary"],
                "Alpha revised",
            )
            self.assertEqual(app.query_one(IssueDetailsPane).values["Priority"], "p0")
            self.assertEqual(
                app.query_one(IssueDetailsPane).values["Last Update"],
                "2026-01-08",
            )
            await pilot.press("q")
            await wait_for(pilot, lambda: overlay_for(app) is None, message="overlay closed")

    async def test_overlay_edit_error_keeps_body_and_reports_status(self) -> None:
        backend = FakeBackend()
        backend.edit_error = FlowBackendError("editor unavailable")
        app = FlowTUI(backend)
        suspend_events: list[str] = []

        @contextmanager
        def fake_suspend(_app: FlowTUI):
            suspend_events.append("suspend")
            yield
            suspend_events.append("resume")

        with patch.object(FlowTUI, "suspend", fake_suspend):
            async with app.run_test(size=(140, 40)) as pilot:
                await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
                await pilot.press("enter")
                overlay = await wait_for(
                    pilot,
                    lambda: overlay_for(app, "a"),
                    message="Alpha overlay",
                )
                markdown = overlay.query_one("#readme-markdown", Markdown)
                await wait_for(
                    pilot,
                    lambda: markdown.source == backend.details["a"].markdown,
                    message="Alpha Markdown",
                )

                await pilot.press("e")
                status = overlay.query_one("#readme-action-status", Static)
                await wait_for(
                    pilot,
                    lambda: "Edit failed: editor unavailable" in str(status.content)
                    and status.has_class("error")
                    and not overlay.action_busy,
                    message="edit action error",
                )
                self.assertEqual(suspend_events, ["suspend", "resume"])
                self.assertEqual(backend.edit_issue_calls, ["a"])
                self.assertEqual(backend.load_project_calls, 1)
                self.assertEqual(markdown.source, backend.details["a"].markdown)
                self.assertTrue(markdown.display)
                await pilot.press("q")

    async def test_refresh_failure_keeps_existing_content(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            backend.project_error = FlowBackendError("backend offline")
            await pilot.press("r")
            await wait_for(
                pilot,
                lambda: app.status == "Refresh failed - press r",
                message="refresh failure",
            )

            self.assertEqual(app.selected_issue_id, "a")
            self.assertEqual(app.query_one(IssueTable).row_count, 3)
            self.assertEqual(app.query_one(IssueTablePane).border_subtitle, "3 issues · Refresh failed - press r (a)")
            self.assertEqual(app.query_one("#filter-project", FilterStatic).value, "Flow State")
            self.assertTrue(app.query_one("#details-scroll", VerticalScroll).display)
            self.assertEqual(app.query_one(IssueDetailsPane).values["Summary"], "Alpha")
            self.assertEqual(backend.load_project_calls, 2)
            self.assertEqual(backend.load_issue_calls, [])

    async def test_keyboard_shortcuts_focus_filters_and_run_overlay_actions(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            table = app.query_one(IssueTable)
            query_input = app.query_one("#filter-query", Input)
            state_filter = app.query_one("#filter-state", Select)
            priority_filter = app.query_one("#filter-priority", Select)
            sort_select = app.query_one("#filter-sort", Select)

            await pilot.press("s")
            await pilot.pause()
            self.assertIs(app.focused, query_input)
            await pilot.press("b", "e", "t", "a")
            self.assertEqual(query_input.value, "beta")
            await pilot.press("enter")
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["b"] and is_ready(app, "b"),
                message="typed search",
            )
            self.assertIs(app.focused, table)

            await pilot.press("u")
            await pilot.pause()
            self.assertIs(app.focused, state_filter)
            table.focus()
            await pilot.pause()

            await pilot.press("p")
            await pilot.pause()
            self.assertIs(app.focused, priority_filter)
            table.focus()
            await pilot.pause()

            type_filter = app.query_one("#filter-type", Select)
            await pilot.press("t")
            await pilot.pause()
            self.assertIs(app.focused, type_filter)
            table.focus()
            await pilot.pause()

            detail_status = app.query_one("#detail-status", Select)
            detail_priority = app.query_one("#detail-priority", Select)
            detail_type = app.query_one("#detail-type", Select)
            await pilot.press("U")
            await pilot.pause()
            self.assertIs(app.focused, detail_status)
            table.focus()
            await pilot.pause()

            await pilot.press("shift+p")
            await pilot.pause()
            self.assertIs(app.focused, detail_priority)
            table.focus()
            await pilot.pause()

            await pilot.press("shift+t")
            await pilot.pause()
            self.assertIs(app.focused, detail_type)

            await pilot.press("i")
            await pilot.pause()
            tabs = app.query_one("#issue-tabs ContentTabs", ContentTabs)
            self.assertIs(app.focused, tabs)
            await pilot.press("right")
            await pilot.pause()
            self.assertEqual(
                app.query_one("#issue-tabs", TabbedContent).active,
                "tab-overview",
            )

            await pilot.press("a")
            await pilot.pause()
            self.assertIs(app.focused, table)

            await pilot.press("f")
            await pilot.pause()
            self.assertIs(app.focused, sort_select)
            table.focus()
            await pilot.pause()

            await pilot.press("enter")
            overlay = await wait_for(
                pilot,
                lambda: overlay_for(app, "b"),
                message="Beta overlay",
            )
            window = overlay.query_one("#readme-window", Vertical)
            self.assertEqual(window.border_subtitle, "Edit (e)")
            self.assertEqual(len(overlay.query("#readme-edit")), 0)
            self.assertEqual(len(overlay.query("#readme-open")), 0)

            await pilot.press("e")
            status = overlay.query_one("#readme-action-status", Static)
            await wait_for(
                pilot,
                lambda: backend.edit_issue_calls == ["b"]
                and "Saved" in str(status.content)
                and not overlay.action_busy,
                message="edit shortcut",
            )
            await pilot.press("q")
            await wait_for(pilot, lambda: overlay_for(app) is None, message="overlay closed")

    async def test_overlay_action_status_clears_after_timeout(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)
        self.assertEqual(ReadmeOverlay.STATUS_DURATION, 3.0)
        with patch.object(ReadmeOverlay, "STATUS_DURATION", 0.5):
            async with app.run_test(size=(140, 40)) as pilot:
                await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
                await pilot.press("enter")
                overlay = await wait_for(
                    pilot,
                    lambda: overlay_for(app, "a"),
                    message="Alpha overlay",
                )
                await wait_for(
                    pilot,
                    lambda: overlay.query_one("#readme-markdown", Markdown).source
                    == backend.details["a"].markdown,
                    message="Alpha Markdown",
                )
                await pilot.press("e")
                status = overlay.query_one("#readme-action-status", Static)
                await wait_for(
                    pilot,
                    lambda: backend.edit_issue_calls == ["a"]
                    and "Saved" in str(status.content),
                    message="edit saved status",
                )
                await wait_for(
                    pilot,
                    lambda: str(status.content) == ReadmeOverlay.STATUS_HINT
                    and not status.has_class("error"),
                    message="status reset to hint",
                )
                await pilot.press("q")

    async def test_dynamic_due_sorting_and_row_backgrounds(self) -> None:
        today = date.today()
        urgent = IssueSummary(id="u", title="Urgent", state="open", priority="p1", type="fix", due=today + timedelta(days=3))
        overdue = IssueSummary(id="o", title="Overdue", state="closed", priority="p2", type="feature", due=today - timedelta(days=2))
        soon = IssueSummary(id="s", title="Soon", state="in-progress", priority="p3", type="study", due=today + timedelta(days=10))
        edge_soon = IssueSummary(id="e", title="EdgeSoon", state="open", priority="p2", type="fix", due=today + timedelta(days=15))
        later = IssueSummary(id="l", title="Later", state="open", priority="p3", type="feature", due=today + timedelta(days=25))
        none_due = IssueSummary(id="n", title="Unscheduled", state="open", priority="p3", type="study", due=None)
        backend = FakeBackend()
        backend.summaries = [none_due, later, soon, urgent, edge_soon, overdue]
        backend.details = {item.id: IssueDetail(item, "") for item in backend.summaries}
        app = FlowTUI(backend)

        self.assertEqual(due_urgency(overdue.due, today=today), "urgent")
        self.assertEqual(due_urgency(urgent.due, today=today), "urgent")
        self.assertEqual(due_urgency(soon.due, today=today), "soon")
        self.assertEqual(due_urgency(edge_soon.due, today=today), "soon")
        self.assertEqual(due_urgency(later.due, today=today), "later")
        self.assertEqual(due_urgency(none_due.due, today=today), "none")
        self.assertLess(due_sort_key(overdue, today=today), due_sort_key(urgent, today=today))

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "o"), message="sorted urgent first")
            self.assertEqual(visible_ids(app), ["o", "u", "s", "e", "l", "n"])
            table = app.query_one(IssueTable)
            # Row 0 (overdue, active) uses bright red bg; row 1 (urgent, inactive) uses muted red bg
            row0 = table._render_line(1, 0, table.size.width, table.rich_style)
            row1 = table._render_line(2, 0, table.size.width, table.rich_style)
            row2 = table._render_line(3, 0, table.size.width, table.rich_style)
            row4 = table._render_line(5, 0, table.size.width, table.rich_style)
            def col_bg(strip, column: int) -> str | None:
                for seg in strip._segments:
                    if seg.style and seg.style.meta.get("column") == column:
                        return seg.style.bgcolor.name if seg.style.bgcolor else None
                return None

            row5 = table._render_line(6, 0, table.size.width, table.rich_style)
            self.assertEqual(col_bg(row0, 0), DUE_ROW_BACKGROUNDS["urgent"][1])
            self.assertEqual(col_bg(row0, 1), DUE_ROW_BACKGROUNDS["urgent"][1])
            # Inactive rows highlight Issue ID (col 0) with active_bg; rest of row uses inactive_bg
            self.assertEqual(col_bg(row1, 0), DUE_ROW_BACKGROUNDS["urgent"][1])
            self.assertEqual(col_bg(row1, 1), DUE_ROW_BACKGROUNDS["urgent"][0])
            self.assertEqual(row1._segments[-1].style.bgcolor.name, DUE_ROW_BACKGROUNDS["urgent"][0])
            self.assertEqual(col_bg(row2, 0), DUE_ROW_BACKGROUNDS["soon"][1])
            self.assertEqual(col_bg(row2, 1), DUE_ROW_BACKGROUNDS["soon"][0])
            self.assertEqual(col_bg(row4, 0), DUE_ROW_BACKGROUNDS["later"][1])
            self.assertEqual(col_bg(row4, 1), DUE_ROW_BACKGROUNDS["later"][0])
            self.assertEqual(col_bg(row5, 0), DUE_ROW_BACKGROUNDS["none"][1])
            # Issue ID foreground follows current theme's text-primary
            self.assertEqual(
                str(table.get_row_at(0)[0].style).lower(),
                app.get_css_variables()["text-primary"].lower(),
            )
            row0_colors = {
                seg.text.strip(): seg.style.color.name
                for seg in row0._segments
                if seg.text.strip() and seg.style and seg.style.color
            }
            self.assertEqual(row0_colors.get("closed"), EXACT_RED)
            self.assertEqual(row0_colors.get("p2"), ORANGE)
            self.assertEqual(row0_colors.get("feature"), TYPE_STYLES["feature"])

            # Check exact field text colors in table and metadata after updates
            status_cell = table.get_row_at(0)[1]
            self.assertEqual(str(status_cell.style), EXACT_RED)
            self.assertEqual(str(table.get_row_at(1)[1].style), EXACT_GREEN)
            self.assertEqual(str(table.get_row_at(2)[1].style), ORANGE)
            self.assertEqual(str(table.get_row_at(1)[2].style), EXACT_RED)
            self.assertEqual(str(table.get_row_at(0)[2].style), ORANGE)
            self.assertEqual(str(table.get_row_at(2)[2].style), EXACT_GREEN)
            self.assertEqual(str(table.get_row_at(1)[3].style), TYPE_STYLES["fix"])

            status_select = app.query_one("#detail-status", DetailSelect)
            priority_select = app.query_one("#detail-priority", DetailSelect)
            type_select = app.query_one("#detail-type", DetailSelect)
            self.assertEqual(str(status_select.query_one("#label", Static).content.style), EXACT_RED)
            self.assertEqual(str(priority_select.query_one("#label", Static).content.style), ORANGE)
            self.assertEqual(str(type_select.query_one("#label", Static).content.style), TYPE_STYLES["feature"])
            self.assertEqual(status_select.styles.border.top[1].rgb, (255, 0, 0))
            self.assertEqual(priority_select.styles.border.top[1].rgb, (255, 140, 0))
            self.assertEqual(type_select.styles.border.top[1].rgb, (56, 189, 248))

            status_select.value = "open"
            await answer_confirmation(pilot, app)
            await wait_for(
                pilot,
                lambda: backend.update_issue_calls[-1] == ("o", {"state": "open"})
                and is_ready(app, "o"),
                message="status updated to open",
            )
            self.assertEqual(str(status_select.query_one("#label", Static).content.style), EXACT_GREEN)
            self.assertEqual(status_select.styles.border.top[1].rgb, (0, 255, 0))
            self.assertEqual(str(table.get_row_at(0)[1].style), EXACT_GREEN)

            # Updating due date moves row dynamically and updates its row color
            due_input = app.query_one("#detail-due", Input)
            due_input.focus()
            due_input.value = (today + timedelta(days=40)).isoformat()
            await pilot.press("enter")
            await answer_confirmation(pilot, app)
            await wait_for(
                pilot,
                lambda: visible_ids(app) == ["u", "s", "e", "l", "o", "n"]
                and is_ready(app, "o"),
                message="row reordered after due change",
            )
            moved_row = table._render_line(5, 0, table.size.width, table.rich_style)
            self.assertEqual(moved_row._segments[0].style.bgcolor.name, DUE_ROW_BACKGROUNDS["later"][1])

            # Switching to a light theme switches to GitHub-style light colors
            app.theme = "textual-light"
            await pilot.pause()
            light_urgent = table._render_line(1, 0, table.size.width, table.rich_style)
            light_soon = table._render_line(3, 0, table.size.width, table.rich_style)
            light_later = table._render_line(5, 0, table.size.width, table.rich_style)
            self.assertEqual(col_bg(light_urgent, 0), DUE_ROW_BACKGROUNDS_LIGHT["urgent"][1])
            self.assertEqual(col_bg(light_urgent, 1), DUE_ROW_BACKGROUNDS_LIGHT["urgent"][0])
            self.assertEqual(col_bg(light_soon, 0), DUE_ROW_BACKGROUNDS_LIGHT["soon"][1])
            self.assertEqual(col_bg(light_soon, 1), DUE_ROW_BACKGROUNDS_LIGHT["soon"][0])
            self.assertEqual(col_bg(light_later, 0), DUE_ROW_BACKGROUNDS_LIGHT["later"][1])
            self.assertEqual(col_bg(light_later, 1), DUE_ROW_BACKGROUNDS_LIGHT["later"][1])
            self.assertEqual(
                str(table.get_row_at(0)[0].style).lower(),
                app.get_css_variables()["text-primary"].lower(),
            )
            self.assertEqual(str(table.get_row_at(0)[1].style), STATE_STYLES_LIGHT["open"])
            self.assertEqual(str(table.get_row_at(0)[2].style), PRIORITY_STYLES_LIGHT["p1"])
            self.assertEqual(str(table.get_row_at(0)[3].style), TYPE_STYLES_LIGHT["fix"])
            self.assertEqual(
                str(status_select.query_one("#label", Static).content.style),
                STATE_STYLES_LIGHT["open"],
            )
            self.assertEqual(
                str(priority_select.query_one("#label", Static).content.style),
                PRIORITY_STYLES_LIGHT["p2"],
            )
            self.assertEqual(
                str(type_select.query_one("#label", Static).content.style),
                TYPE_STYLES_LIGHT["feature"],
            )
            self.assertEqual(status_select.styles.border.top[1].hex, STATE_STYLES_LIGHT["open"].upper())
            self.assertEqual(priority_select.styles.border.top[1].hex, PRIORITY_STYLES_LIGHT["p2"].upper())
            self.assertEqual(type_select.styles.border.top[1].hex, TYPE_STYLES_LIGHT["feature"].upper())

            # PreviewBackend provides 20 varied issues
            self.assertEqual(len(PreviewBackend().load_project().issues), 20)

    async def test_readme_overlay_header_shows_colored_metadata(self) -> None:
        backend = FakeBackend()
        app = FlowTUI(backend)

        async with app.run_test(size=(140, 40)) as pilot:
            await wait_for(pilot, lambda: is_ready(app, "a"), message="initial issue")
            await pilot.press("enter")
            overlay = await wait_for(
                pilot,
                lambda: overlay_for(app, "a"),
                message="Alpha overlay",
            )
            meta = overlay.query_one("#readme-meta", Static).content
            plain = meta.plain
            for expected in (
                "Issue ID: a",
                "Status: open",
                "Priority: p1",
                "Type: fix",
                "Due date: 2026-01-10",
                "Tags: ui, triage",
                "Created on: 2026-01-01",
                "Last Update: 2026-01-05",
                "Issue link: https://github.com/iamprasadraju/FlowState/issues/a",
            ):
                self.assertIn(expected, plain)
            self.assertNotIn("Author:", plain)
            self.assertNotIn("Repository:", plain)

            opened_links: list[str] = []
            app.open_url = lambda url, *, new_tab=True: opened_links.append(url)
            await pilot.click("#readme-meta", offset=(20, 2))
            self.assertEqual(
                opened_links,
                ["https://github.com/iamprasadraju/FlowState/issues/a"],
            )

            def span_style(substring: str) -> str:
                start = plain.index(substring)
                for span in meta.spans:
                    if span.start <= start < span.end:
                        return str(span.style)
                return ""

            self.assertEqual(span_style("open"), EXACT_GREEN)
            self.assertEqual(span_style("p1"), EXACT_RED)
            self.assertEqual(span_style("fix"), TYPE_STYLES["fix"])
            self.assertEqual(span_style("2026-01-10"), EXACT_RED)

            app.theme = "textual-light"
            await pilot.pause()
            light_meta = overlay.query_one("#readme-meta", Static).content
            light_plain = light_meta.plain

            def light_span_style(substring: str) -> str:
                start = light_plain.index(substring)
                for span in light_meta.spans:
                    if span.start <= start < span.end:
                        return str(span.style)
                return ""

            self.assertEqual(light_span_style("open"), STATE_STYLES_LIGHT["open"])
            self.assertEqual(light_span_style("p1"), PRIORITY_STYLES_LIGHT["p1"])
            self.assertEqual(light_span_style("fix"), TYPE_STYLES_LIGHT["fix"])
            await pilot.press("escape")

    def test_preview_backend_edit_updates_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "editor.py"
            script.write_text(
                "import sys\n"
                "from pathlib import Path\n"
                "path = Path(sys.argv[1])\n"
                "path.write_text("
                "path.read_text(encoding='utf-8') + '\\n\\nEdited body marker.\\n', "
                "encoding='utf-8')\n",
                encoding="utf-8",
            )
            editor = f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"
            with patch.dict(os.environ, {"VISUAL": editor, "EDITOR": ""}):
                backend = PreviewBackend()
                before = backend.load_issue("3")
                self.assertIn("## Overview", before.markdown)
                backend.edit_issue("3")
                after = backend.load_issue("3")
                self.assertIn(before.markdown, after.markdown)
                self.assertIn("Edited body marker.", after.markdown)
                self.assertEqual(after.summary, before.summary)
                self.assertEqual(backend.edited, ["3"])

    def test_preview_backend_update_issue_updates_metadata(self) -> None:
        backend = PreviewBackend()
        before = backend.load_issue("1")
        updated = backend.update_issue(
            "1",
            {
                "state": "done",
                "priority": "p0",
                "due": date(2027, 2, 1),
            },
        )
        self.assertEqual(updated.state, "done")
        self.assertEqual(updated.priority, "p0")
        self.assertEqual(updated.due, date(2027, 2, 1))
        self.assertEqual(updated.title, before.summary.title)
        self.assertEqual(backend.load_issue("1").summary, updated)
        self.assertIn(updated, backend.load_project().issues)

        cleared = backend.update_issue("1", {"due": None})
        self.assertIsNone(cleared.due)
        self.assertEqual(cleared.state, "done")

    async def test_theme_shortcut_cycles_all_available_themes(self) -> None:
        app = FlowTUI(FakeBackend())

        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            themes = list(app.available_themes)
            self.assertEqual(app.theme, themes[0])
            self.assertEqual(themes[0], "textual-dark")
            self.assertEqual(app.screen.styles.background.hex, "#0A0A0A")

            for expected in themes[1:]:
                await pilot.press("d")
                await pilot.pause()
                self.assertEqual(app.theme, expected)
                if expected != "textual-dark":
                    self.assertNotEqual(app.screen.styles.background.hex, "#0A0A0A")

            await pilot.press("d")
            await pilot.pause()
            self.assertEqual(app.theme, "textual-dark")
            self.assertEqual(app.screen.styles.background.hex, "#0A0A0A")


if __name__ == "__main__":
    unittest.main()
