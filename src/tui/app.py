from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date
from typing import Any, TypeVar

from textual import work
from textual.app import App, ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.widgets import Header

from .clock import FlipClockOverlay, FlipClockState
from .confirm import ConfirmDialog
from .contracts import (
    FlowBackend,
    IssueDetail,
    IssueSummary,
    ProjectConfig,
    ProjectSnapshot,
)
from .layout import Workspace
from .readme import ReadmeOverlay
from .widgets import (
    ALL_FILTER,
    PRIORITY_ORDER,
    FilterBar,
    FilterCriteria,
    FlowFooter,
    IssueDetailsPane,
    IssueTable,
    IssueTablePane,
    due_sort_key,
    fuzzy_score_fields,
    issue_link,
    issue_title,
)

T = TypeVar("T")
DEFAULT_STATES = frozenset({"closed", "cancelled", "in-review"})
DEFAULT_PRIORITIES = frozenset({"p0"})
DARK_BACKGROUND = "#0a0a0a"


class FlowTUI(App[None]):
    CSS_PATH = "css/flow.tcss"
    TITLE = "Flow State"

    BINDINGS = [
        Binding("s", "search", "Search", show=False),
        Binding("u", "focus_state", "Status", show=False),
        Binding("p", "focus_priority", "Priority", show=False),
        Binding("t", "focus_type", "Type", show=False),
        Binding("f", "focus_sort", "Sort", show=False),
        Binding("a", "focus_issues", "All Issues", show=False),
        Binding("i", "focus_issue_tabs", "Issue", show=False),
        Binding("U,shift+u", "focus_detail_status", "Detail status", show=False),
        Binding("P,shift+p", "focus_detail_priority", "Detail priority", show=False),
        Binding("T,shift+t", "focus_detail_type", "Detail type", show=False),
        Binding("R,shift+r", "reset_filters", "Reset filters", show=False),
        Binding("d", "cycle_theme", "Themes", show=False),
        Binding("c", "open_clock", "Clock"),
        Binding("r", "refresh", "Refresh"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, backend: FlowBackend, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.backend = backend

        self.config: ProjectConfig | None = None
        self.issues: tuple[IssueSummary, ...] = ()
        self.visible_issues: tuple[IssueSummary, ...] = ()
        self.selected_issue_id: str | None = None
        self.status = "Loading..."

        self._snapshot_loaded = False
        self._project_generation = 0
        self._backend_lock: asyncio.Lock | None = None
        self._issue_details: dict[str, IssueDetail] = {}
        self._known_states: set[str] = set(DEFAULT_STATES)
        self._known_priorities: set[str] = set(DEFAULT_PRIORITIES)
        self._search_active = False
        self._search_preload_running = False
        self._preload_token = 0
        self._active_overlay: ReadmeOverlay | None = None
        self._overlay_token = 0
        self._confirm_dialog: ConfirmDialog | None = None
        self._clock_state = FlipClockState()
        self._clock_overlay: FlipClockOverlay | None = None
        self._clock_timer = None

        self._filter_bar: FilterBar
        self._table_pane: IssueTablePane
        self._details_pane: IssueDetailsPane

    def get_css_variables(self) -> dict[str, str]:
        variables = super().get_css_variables()
        if self.current_theme.name == "textual-dark":
            variables["background"] = DARK_BACKGROUND
        return variables

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True, icon="~")
        yield FilterBar()
        yield Workspace(id="workspace")
        yield FlowFooter(compact=True, show_command_palette=False)

    def on_mount(self) -> None:
        self._backend_lock = asyncio.Lock()
        self._filter_bar = self.query_one(FilterBar)
        self._table_pane = self.query_one(IssueTablePane)
        self._details_pane = self.query_one(IssueDetailsPane)
        self._request_project_load(refresh=False)

    def _modal_open(self) -> bool:
        return (
            self._active_overlay is not None
            or self._confirm_dialog is not None
            or self._clock_overlay is not None
        )

    def action_refresh(self) -> None:
        if self._modal_open():
            return
        self._request_project_load(refresh=self._snapshot_loaded)

    def action_search(self) -> None:
        if self._modal_open():
            return
        self._filter_bar.focus_search()

    def action_focus_state(self) -> None:
        if self._modal_open():
            return
        self._filter_bar.focus_state()

    def action_focus_priority(self) -> None:
        if self._modal_open():
            return
        self._filter_bar.focus_priority()

    def action_focus_type(self) -> None:
        if self._modal_open():
            return
        self._filter_bar.focus_type()

    def action_focus_sort(self) -> None:
        if self._modal_open():
            return
        self._filter_bar.focus_sort()

    def action_focus_issues(self) -> None:
        if self._modal_open():
            return
        self._table_pane.focus_table()

    def action_focus_issue_tabs(self) -> None:
        if self._modal_open() or self.selected_issue_id is None:
            return
        self._details_pane.focus_tabs()

    def action_focus_detail_status(self) -> None:
        if self._modal_open() or self.selected_issue_id is None:
            return
        self._details_pane.focus_status()

    def action_focus_detail_priority(self) -> None:
        if self._modal_open() or self.selected_issue_id is None:
            return
        self._details_pane.focus_priority()

    def action_focus_detail_type(self) -> None:
        if self._modal_open() or self.selected_issue_id is None:
            return
        self._details_pane.focus_type()

    def action_reset_filters(self) -> None:
        if self._modal_open() or not self._snapshot_loaded:
            return
        self._filter_bar.reset_filters()
        self._apply_filters(focus=True)

    def action_cycle_theme(self) -> None:
        themes = list(self.available_themes)
        try:
            index = themes.index(self.theme)
        except ValueError:
            index = -1
        self.theme = themes[(index + 1) % len(themes)]

    def watch_theme(self, theme_name: str) -> None:
        if not self.is_mounted or not self._snapshot_loaded:
            return
        self._table_pane.refresh_theme()
        self._details_pane.refresh_theme(
            states=sorted(self._known_states),
            priorities=sorted(self._known_priorities),
        )
        if self._active_overlay is not None:
            self._active_overlay.refresh_theme()

    def action_open_clock(self) -> None:
        if self._modal_open():
            return
        self._cancel_clock_notice()
        overlay = FlipClockOverlay(self._clock_state)
        self._clock_overlay = overlay
        self.push_screen(
            overlay,
            callback=lambda result, active=overlay: self._on_clock_closed(active),
        )

    def _on_clock_closed(self, overlay: FlipClockOverlay) -> None:
        if self._clock_overlay is overlay:
            self._clock_overlay = None
        self._schedule_clock_notice()
        self._table_pane.focus_table()

    def _schedule_clock_notice(self) -> None:
        self._cancel_clock_notice()
        if (
            self._clock_state.mode == "countdown"
            and self._clock_state.running
        ):
            remaining = self._clock_state.remaining_seconds()
            if remaining > 0:
                self._clock_timer = self.set_timer(
                    remaining,
                    self._on_clock_finished,
                )
        elif self._clock_state.consume_finished_notice():
            self.bell()
            self._set_status("Timer finished!")

    def _cancel_clock_notice(self) -> None:
        if self._clock_timer is not None:
            self._clock_timer.stop()
            self._clock_timer = None

    def _on_clock_finished(self) -> None:
        self._clock_timer = None
        if self._clock_state.consume_finished_notice():
            self.bell()
            self._set_status("Timer finished!")

    def on_filter_bar_changed(self, event: FilterBar.Changed) -> None:
        event.stop()
        if not self._snapshot_loaded:
            return
        self._apply_filters(focus=False)

    def on_filter_bar_submitted(self, event: FilterBar.Submitted) -> None:
        event.stop()
        if not self._snapshot_loaded:
            return
        self._apply_filters(focus=True)

    def on_issue_table_issue_highlighted(
        self, event: IssueTable.IssueHighlighted
    ) -> None:
        event.stop()
        if not self._snapshot_loaded:
            return
        self._select_issue(event.issue_id)

    def on_issue_table_issue_activated(self, event: IssueTable.IssueActivated) -> None:
        event.stop()
        if not self._snapshot_loaded:
            return
        self._open_readme_overlay(event.issue_id)

    def on_issue_details_pane_field_changed(
        self, event: IssueDetailsPane.FieldChanged
    ) -> None:
        event.stop()
        if (
            not self._snapshot_loaded
            or self._modal_open()
            or event.issue_id != self.selected_issue_id
        ):
            return
        if event.field in ("state", "priority", "type", "due"):
            if event.field == "due":
                if event.value is not None and not isinstance(event.value, date):
                    return
            elif not isinstance(event.value, str):
                return
            self._confirm_field_change(event.issue_id, event.field, event.value)
            return
        self._update_issue_field(event.issue_id, event.field, event.value)

    def on_issue_details_pane_field_invalid(
        self, event: IssueDetailsPane.FieldInvalid
    ) -> None:
        event.stop()
        self._set_status(event.message)

    def on_issue_details_pane_detail_requested(
        self, event: IssueDetailsPane.DetailRequested
    ) -> None:
        event.stop()
        if (
            not self._snapshot_loaded
            or event.issue_id != self.selected_issue_id
            or self._summary_for(event.issue_id) is None
        ):
            return
        detail = self._issue_details.get(event.issue_id)
        if detail is not None:
            self._details_pane.set_issue_detail(detail)
            return
        self._load_pane_detail(event.issue_id, self._project_generation)

    @work(group="backend")
    async def _load_pane_detail(self, issue_id: str, generation: int) -> None:
        try:
            detail = await self._call_backend(self.backend.load_issue, issue_id)
        except Exception as error:
            if (
                generation == self._project_generation
                and issue_id == self.selected_issue_id
            ):
                self._details_pane.show_section_error(
                    self._error_message(error)
                )
            return
        if generation != self._project_generation:
            return
        self._issue_details[issue_id] = detail
        if issue_id == self.selected_issue_id:
            self._details_pane.set_issue_detail(detail)

    def _sync_pane_detail(self, issue_id: str, detail: IssueDetail) -> None:
        if issue_id == self.selected_issue_id:
            self._details_pane.set_issue_detail(detail)

    def _confirm_field_change(
        self,
        issue_id: str,
        field: str,
        value: str | date | None,
    ) -> None:
        if self._confirm_dialog is not None:
            return
        summary = self._summary_for(issue_id)
        if summary is None:
            return
        labels = {
            "state": "status",
            "priority": "priority",
            "type": "type",
            "due": "due date",
        }
        label = labels[field]
        if field == "state":
            current = summary.state
        elif field == "priority":
            current = summary.priority
        elif field == "type":
            current = summary.type
        else:
            current = summary.due.isoformat() if summary.due is not None else "—"
        value_text = (
            value.isoformat()
            if isinstance(value, date)
            else (value or "—")
        )
        dialog = ConfirmDialog(
            f"Change {label}?",
            f"Change {label} from {current or '—'} to {value_text}?",
        )
        self._confirm_dialog = dialog
        self.push_screen(
            dialog,
            callback=lambda confirmed, active=dialog: self._on_confirm_closed(
                active,
                confirmed,
                issue_id,
                field,
                value,
            ),
        )

    def _on_confirm_closed(
        self,
        dialog: ConfirmDialog,
        confirmed: bool | None,
        issue_id: str,
        field: str,
        value: str | date | None,
    ) -> None:
        if self._confirm_dialog is dialog:
            self._confirm_dialog = None
        if (
            not confirmed
            or not self._snapshot_loaded
            or self._active_overlay is not None
            or self.selected_issue_id != issue_id
        ):
            if self.selected_issue_id == issue_id:
                self._select_issue(issue_id)
            return
        self._update_issue_field(issue_id, field, value)

    def _update_issue_field(
        self,
        issue_id: str,
        field: str,
        value: str | date | None,
    ) -> None:
        self._details_pane.set_busy(True)
        self._set_status("Saving...")
        self._apply_issue_update(issue_id, field, value)

    @work(group="backend")
    async def _apply_issue_update(
        self,
        issue_id: str,
        field: str,
        value: str | date | None,
    ) -> None:
        try:
            await self._call_backend(
                self.backend.update_issue,
                issue_id,
                {field: value},
            )
        except Exception as error:
            if self.selected_issue_id == issue_id:
                self._details_pane.set_busy(False)
                self._select_issue(issue_id)
            else:
                self._details_pane.set_busy(False)
            self._set_status(f"Update failed: {self._error_message(error)}")
            return

        self._project_generation += 1
        generation = self._project_generation
        self._preload_token += 1
        self._search_preload_running = False

        try:
            snapshot = await self._call_backend(self.backend.load_project)
        except Exception as error:
            if self.selected_issue_id == issue_id:
                self._details_pane.set_busy(False)
                self._select_issue(issue_id)
            else:
                self._details_pane.set_busy(False)
            self._set_status(
                f"Updated, but reload failed: {self._error_message(error)}"
            )
            if self._search_active and self._snapshot_loaded:
                self._ensure_search_index()
            return
        if generation != self._project_generation:
            self._details_pane.set_busy(False)
            return
        self._apply_snapshot(snapshot, preserve=True)
        self._details_pane.set_busy(False)

    def on_readme_overlay_retry_requested(
        self, event: ReadmeOverlay.RetryRequested
    ) -> None:
        event.stop()
        overlay = self._active_overlay
        if overlay is None:
            return
        if self._summary_for(event.issue_id) is None:
            overlay.show_error("Issue is no longer available.")
            return
        self._overlay_token += 1
        token = self._overlay_token
        overlay.set_action_status("")
        overlay.show_loading()
        self._load_overlay_detail(
            overlay,
            event.issue_id,
            token,
            self._project_generation,
        )

    def on_readme_overlay_edit_requested(
        self, event: ReadmeOverlay.EditRequested
    ) -> None:
        event.stop()
        self._start_overlay_edit(event.issue_id)

    def _request_project_load(self, *, refresh: bool) -> None:
        preserve = refresh and self._snapshot_loaded
        self._project_generation += 1
        generation = self._project_generation
        self._preload_token += 1
        self._search_preload_running = False

        if preserve:
            self._set_status("Refreshing...")
        else:
            self._snapshot_loaded = False
            self.visible_issues = ()
            self._table_pane.show_placeholder("Loading issues...")
            self._details_pane.show_placeholder("Loading project...")
            self._set_status("Loading...")

        self._load_project(generation, preserve)

    @work(group="backend")
    async def _load_project(self, generation: int, preserve: bool) -> None:
        try:
            snapshot = await self._call_backend(self.backend.load_project)
        except Exception as error:
            if generation != self._project_generation:
                return
            self._handle_project_error(error, preserve=preserve)
            return

        if generation != self._project_generation:
            return
        self._apply_snapshot(snapshot, preserve=preserve)

    def _apply_snapshot(self, snapshot: ProjectSnapshot, *, preserve: bool) -> None:
        self._snapshot_loaded = True
        self.config = snapshot.config
        self.issues = tuple(snapshot.issues)
        self._known_states.update(
            issue.state.strip() for issue in self.issues if issue.state.strip()
        )
        self._known_priorities.update(
            issue.priority.strip()
            for issue in self.issues
            if issue.priority.strip()
        )
        self._issue_details.clear()
        self._preload_token += 1
        self._search_preload_running = False
        self._filter_bar.populate(
            snapshot.config,
            self.issues,
            states=self._known_states,
            priorities=self._known_priorities,
        )
        self._apply_filters(focus=not preserve)

    def _apply_filters(self, *, focus: bool) -> None:
        criteria = self._filter_bar.criteria()
        self._search_active = bool(criteria.query)
        self._ensure_search_index()
        filtered = self._filtered_issues(criteria)
        self.visible_issues = filtered

        ids = {issue.id for issue in filtered}
        if self.selected_issue_id in ids:
            target_id = self.selected_issue_id
        elif filtered:
            target_id = filtered[0].id
        else:
            target_id = None

        if filtered:
            self._table_pane.show_issues(filtered, selected_id=target_id)
        elif self.issues:
            self._table_pane.show_issues(())
        else:
            self._table_pane.show_issues(())
            self._table_pane.show_placeholder(
                "No issues yet.\nCreate one with  flow create \"#<id> <title>\"."
            )

        if target_id is None:
            self.selected_issue_id = None
            self._details_pane.show_placeholder(self._empty_detail_text())
            self._set_status("Ready")
            return

        self._select_issue(target_id, focus=focus)

    def _select_issue(self, issue_id: str, *, focus: bool = False) -> None:
        summary = self._summary_for(issue_id)
        if summary is None:
            return
        self.selected_issue_id = issue_id
        config = self.config
        if config is None:
            config = ProjectConfig(project="", author="", repo_url="")
        self._details_pane.show_issue(
            summary,
            config,
            states=sorted(self._known_states),
            priorities=sorted(self._known_priorities),
            detail=self._issue_details.get(issue_id),
        )
        self._set_status("Ready")
        if focus:
            self._table_pane.focus_table()

    def _open_readme_overlay(self, issue_id: str) -> None:
        if self._modal_open():
            return
        summary = self._summary_for(issue_id)
        if summary is None:
            return
        self._select_issue(issue_id)
        detail = self._issue_details.get(issue_id)
        overlay = ReadmeOverlay(summary, detail, self.config)
        self._active_overlay = overlay
        self._overlay_token += 1
        token = self._overlay_token
        self.push_screen(
            overlay,
            callback=lambda result, active=overlay: self._on_overlay_closed(
                active, result
            ),
        )
        if detail is None:
            self._load_overlay_detail(
                overlay,
                issue_id,
                token,
                self._project_generation,
            )

    def _on_overlay_closed(self, overlay: ReadmeOverlay, result: None) -> None:
        if self._active_overlay is overlay:
            self._active_overlay = None
            self._overlay_token += 1
        self._table_pane.focus_table()

    def _is_active_overlay(self, overlay: ReadmeOverlay, token: int) -> bool:
        return self._active_overlay is overlay and token == self._overlay_token

    @work(group="backend")
    async def _load_overlay_detail(
        self,
        overlay: ReadmeOverlay,
        issue_id: str,
        token: int,
        generation: int,
    ) -> None:
        try:
            detail = await self._call_backend(self.backend.load_issue, issue_id)
        except Exception as error:
            if (
                generation == self._project_generation
                and self._is_active_overlay(overlay, token)
            ):
                overlay.show_error(self._error_message(error))
            return

        if generation != self._project_generation:
            return
        self._issue_details[issue_id] = detail
        self._sync_pane_detail(issue_id, detail)
        if not self._is_active_overlay(overlay, token):
            return
        overlay.show_issue(detail)
        if self._search_active and self._snapshot_loaded:
            self._apply_filters(focus=False)

    def _start_overlay_edit(self, issue_id: str) -> None:
        overlay = self._active_overlay
        if overlay is None or overlay.action_busy:
            return
        overlay.set_action_busy(True)
        overlay.set_action_status("Opening editor...", transient=False)
        self._edit_issue_external(overlay, issue_id, self._overlay_token)

    @work(group="backend")
    async def _edit_issue_external(
        self,
        overlay: ReadmeOverlay,
        issue_id: str,
        token: int,
    ) -> None:
        try:
            await self._call_edit_backend(issue_id)
        except Exception as error:
            if self._is_active_overlay(overlay, token):
                overlay.set_action_busy(False)
                overlay.set_action_status(
                    f"Edit failed: {self._error_message(error)}",
                    error=True,
                )
            return

        if self._is_active_overlay(overlay, token):
            overlay.set_action_status("Reloading issue...", transient=False)
        self._project_generation += 1
        generation = self._project_generation
        self._preload_token += 1
        self._search_preload_running = False

        try:
            snapshot = await self._call_backend(self.backend.load_project)
        except Exception as error:
            if self._is_active_overlay(overlay, token):
                overlay.set_action_busy(False)
                overlay.set_action_status(
                    f"Edited, but reload failed: {self._error_message(error)}",
                    error=True,
                )
            if self._search_active and self._snapshot_loaded:
                self._ensure_search_index()
            return
        if generation != self._project_generation:
            return

        self._apply_snapshot(snapshot, preserve=True)
        if not self._is_active_overlay(overlay, token):
            return
        if self._summary_for(issue_id) is None:
            overlay.set_action_busy(False)
            overlay.set_action_status(
                "Issue no longer exists after edit.",
                error=True,
            )
            return

        try:
            detail = await self._call_backend(self.backend.load_issue, issue_id)
        except Exception as error:
            if self._is_active_overlay(overlay, token):
                overlay.set_action_busy(False)
                overlay.set_action_status(
                    f"Reload failed: {self._error_message(error)}",
                    error=True,
                )
                overlay.show_error(self._error_message(error))
            return
        if not self._is_active_overlay(overlay, token):
            return
        self._issue_details[issue_id] = detail
        self._sync_pane_detail(issue_id, detail)
        overlay.show_issue(detail)
        overlay.set_action_busy(False)
        overlay.set_action_status("Saved")

    def _handle_project_error(self, error: Exception, *, preserve: bool) -> None:
        if preserve and self._snapshot_loaded:
            self._set_status("Refresh failed - press r")
            return

        message = self._error_message(error)
        self._snapshot_loaded = False
        self.config = None
        self.issues = ()
        self.visible_issues = ()
        self.selected_issue_id = None
        self._issue_details.clear()
        self._known_states.clear()
        self._known_states.update(DEFAULT_STATES)
        self._known_priorities.clear()
        self._known_priorities.update(DEFAULT_PRIORITIES)
        self._preload_token += 1
        self._search_preload_running = False
        self._search_active = False

        self._filter_bar.show_project_unavailable()
        self._table_pane.show_placeholder("Could not load issues.\nPress r to retry.")
        error_text = f"Could not load project.\n{message}\n\nPress r to retry."
        self._details_pane.show_placeholder(error_text, error=True)
        self._set_status("Error - press r")

    def _ensure_search_index(self) -> None:
        if (
            not self._search_active
            or self._search_preload_running
            or not self.issues
        ):
            return
        if all(issue.id in self._issue_details for issue in self.issues):
            return
        self._preload_token += 1
        token = self._preload_token
        self._search_preload_running = True
        self._preload_issue_details(token, self._project_generation)

    @work(group="backend")
    async def _preload_issue_details(self, token: int, generation: int) -> None:
        completed = False
        try:
            for issue in self.issues:
                if generation != self._project_generation or token != self._preload_token:
                    return
                if issue.id in self._issue_details:
                    continue
                try:
                    detail = await self._call_backend(
                        self.backend.load_issue, issue.id
                    )
                except Exception:
                    detail = IssueDetail(issue, "")
                if generation != self._project_generation or token != self._preload_token:
                    return
                self._issue_details[issue.id] = detail
                self._sync_pane_detail(issue.id, detail)
            completed = True
        finally:
            if token == self._preload_token:
                self._search_preload_running = False
        if completed and self._snapshot_loaded and self._search_active:
            self._apply_filters(focus=False)

    def _search_fields(self, issue: IssueSummary) -> tuple[tuple[str, float, bool], ...]:
        repo_url = self.config.repo_url if self.config is not None else ""
        generated_link = issue_link(repo_url, issue.id)
        fields: list[tuple[str, float, bool]] = [
            (issue.id, 10.0, False),
            (issue_title(issue), 6.0, True),
            (" ".join(issue.tags), 5.0, True),
            (issue.state, 4.0, False),
            (issue.priority, 4.0, False),
            (issue.type, 4.0, False),
            (issue.due.isoformat() if issue.due is not None else "", 3.0, False),
            (issue.date.isoformat() if issue.date is not None else "", 2.5, False),
            (issue.updated.isoformat() if issue.updated is not None else "", 2.5, False),
            (generated_link, 2.0, False),
            (issue.link, 2.0, False),
        ]
        detail = self._issue_details.get(issue.id)
        if detail is not None and detail.markdown:
            fields.append((detail.markdown, 1.0, True))
        return tuple(
            (text, weight, allow) for text, weight, allow in fields if text.strip()
        )

    def _filtered_issues(self, criteria: FilterCriteria) -> tuple[IssueSummary, ...]:
        query = criteria.query.strip()
        scored: list[tuple[float, IssueSummary]] = []

        for issue in self.issues:
            if criteria.state != ALL_FILTER and issue.state.strip() != criteria.state:
                continue
            if (
                criteria.priority != ALL_FILTER
                and issue.priority.strip() != criteria.priority
            ):
                continue
            if (
                criteria.type != ALL_FILTER
                and issue.type.strip() != criteria.type
            ):
                continue
            if query:
                score = fuzzy_score_fields(query, self._search_fields(issue))
                if score is None:
                    continue
                scored.append((score, issue))
            else:
                scored.append((0.0, issue))

        if query and criteria.sort == "default":
            scored.sort(key=lambda pair: (-pair[0], due_sort_key(pair[1])))
            return tuple(issue for _, issue in scored)

        filtered = [issue for _, issue in scored]
        self._sort_issues(filtered, criteria.sort)
        return tuple(filtered)

    @staticmethod
    def _sort_issues(issues: list[IssueSummary], sort: str) -> None:
        if sort == "default":
            issues.sort(key=due_sort_key)
        elif sort == "date_desc":
            issues.sort(
                key=lambda issue: (
                    issue.date is None,
                    -(issue.date.toordinal() if issue.date is not None else 0),
                )
            )
        elif sort == "date_asc":
            issues.sort(
                key=lambda issue: (
                    issue.date is None,
                    issue.date.toordinal() if issue.date is not None else 0,
                )
            )
        elif sort == "priority":
            issues.sort(
                key=lambda issue: (
                    PRIORITY_ORDER.get(issue.priority.strip().lower(), 99),
                    issue_title(issue).casefold(),
                )
            )
        elif sort == "state":
            issues.sort(
                key=lambda issue: (issue.state.strip().casefold(), issue_title(issue).casefold())
            )
        elif sort == "title":
            issues.sort(key=lambda issue: issue_title(issue).casefold())
        elif sort == "key":
            issues.sort(key=lambda issue: self._issue_id_sort_key(issue.id))

    @staticmethod
    def _issue_id_sort_key(issue_id: str) -> tuple[int, int | str]:
        normalized = issue_id.strip()
        if normalized.isdigit():
            return (0, int(normalized))
        return (1, normalized.casefold())

    def _empty_detail_text(self) -> str:
        if self.issues:
            return "No issues match these filters."
        return "No issues to display.\nCreate one with  flow create \"#<id> <title>\"."

    def _set_status(self, status: str) -> None:
        if (
            status == "Ready"
            and self._search_active
            and self._search_preload_running
        ):
            status = "Searching..."
        self.status = status
        if not self._snapshot_loaded:
            self._table_pane.set_subtitle(status)
            return

        total = len(self.issues)
        visible = len(self.visible_issues)
        if visible == total:
            counts = f"{total} issue" if total == 1 else f"{total} issues"
        else:
            counts = f"{visible} of {total}"
        self._table_pane.set_subtitle(f"{counts} · {status}")

    async def _call_backend(self, method: Callable[..., T], *args: Any) -> T:
        lock = self._backend_lock
        if lock is None:
            raise RuntimeError("Backend called before the app was mounted.")
        async with lock:
            return await asyncio.to_thread(method, *args)

    async def _call_edit_backend(self, issue_id: str) -> None:
        lock = self._backend_lock
        if lock is None:
            raise RuntimeError("Backend called before the app was mounted.")
        async with lock:
            try:
                with self.suspend():
                    error: BaseException | None = None
                    try:
                        self.backend.edit_issue(issue_id)
                    except BaseException as exc:
                        error = exc
            except SuspendNotSupported:
                self.backend.edit_issue(issue_id)
                return
            if error is not None:
                raise error

    def _summary_for(self, issue_id: str) -> IssueSummary | None:
        for issue in self.issues:
            if issue.id == issue_id:
                return issue
        return None

    @staticmethod
    def _error_message(error: Exception) -> str:
        return str(error).strip() or type(error).__name__


if __name__ == "__main__":
    raise SystemExit(
        "FlowTUI needs a FlowBackend. Use tui.preview or launch it from your backend."
    )
