from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Click
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Markdown, Static

from .contracts import IssueDetail, IssueSummary
from .widgets import issue_title


class ReadmeOverlay(ModalScreen[None]):
    STATUS_HINT = "Esc/q Close · r Retry"
    STATUS_DURATION = 3.0
    EDIT_LABEL = "Edit (e)"

    BINDINGS = [
        ("escape", "close", "Close"),
        ("q", "close", "Close"),
        ("r", "retry", "Retry"),
        ("e", "edit", "Edit"),
    ]

    class EditRequested(Message):
        def __init__(self, issue_id: str) -> None:
            super().__init__()
            self.issue_id = issue_id

    class RetryRequested(Message):
        def __init__(self, issue_id: str) -> None:
            super().__init__()
            self.issue_id = issue_id

    def __init__(
        self,
        summary: IssueSummary,
        detail: IssueDetail | None = None,
    ) -> None:
        super().__init__(id="readme-overlay")
        self.summary = summary
        self.detail = detail
        self.action_busy = False
        self._status_timer = None
        self._state: tuple[str, IssueDetail | str | None] = (
            ("issue", detail) if detail is not None else ("loading", None)
        )

    @property
    def issue_id(self) -> str:
        return self.summary.id

    def compose(self) -> ComposeResult:
        with Vertical(id="readme-window"):
            yield Static(
                issue_title(self.summary),
                id="readme-title",
                classes="readme-title",
                markup=False,
            )
            yield Static(
                self._meta_text(self.summary),
                id="readme-meta",
                classes="readme-meta",
                markup=False,
            )
            with VerticalScroll(id="readme-scroll"):
                yield Markdown("", id="readme-markdown")
                yield Static(
                    "Loading readme...",
                    id="readme-placeholder",
                    classes="readme-placeholder",
                    markup=False,
                )
            with Horizontal(id="readme-actions"):
                yield Static(
                    self.STATUS_HINT,
                    id="readme-action-status",
                    classes="readme-status",
                    markup=False,
                )

    def on_mount(self) -> None:
        self.query_one("#readme-window", Vertical).border_subtitle = self.EDIT_LABEL
        self._render_state()
        self.query_one("#readme-scroll", VerticalScroll).focus()

    def show_loading(self) -> None:
        self._state = ("loading", None)
        if self.is_mounted:
            self._render_state()

    def show_issue(self, detail: IssueDetail) -> None:
        self.detail = detail
        self.summary = detail.summary
        self._state = ("issue", detail)
        if self.is_mounted:
            self._render_state()

    def show_error(self, message: str) -> None:
        self._state = ("error", message)
        if self.is_mounted:
            self._render_state()

    def set_action_busy(self, busy: bool) -> None:
        self.action_busy = busy

    def set_action_status(
        self,
        message: str,
        *,
        error: bool = False,
        transient: bool = True,
    ) -> None:
        self._cancel_status_timer()
        status = self.query_one("#readme-action-status", Static)
        if message:
            status.set_class(error, "error")
            status.update(message)
        else:
            status.set_class(False, "error")
            status.update(self.STATUS_HINT)
        if transient and message:
            self._status_timer = self.set_timer(
                self.STATUS_DURATION,
                self._clear_action_status,
            )

    def _cancel_status_timer(self) -> None:
        if self._status_timer is not None:
            self._status_timer.stop()
            self._status_timer = None

    def _clear_action_status(self) -> None:
        self._status_timer = None
        status = self.query_one("#readme-action-status", Static)
        status.set_class(False, "error")
        status.update(self.STATUS_HINT)

    def action_close(self) -> None:
        self.dismiss()

    def action_retry(self) -> None:
        if self.action_busy:
            return
        self.post_message(self.RetryRequested(self.issue_id))

    def action_edit(self) -> None:
        if self.action_busy:
            return
        self.post_message(self.EditRequested(self.issue_id))

    def on_click(self, event: Click) -> None:
        window = self.query_one("#readme-window", Vertical)
        region = window.region
        if event.screen_offset.y != region.bottom - 1:
            return
        if event.screen_offset.x < region.right - len(self.EDIT_LABEL) - 1:
            return
        event.stop()
        self.action_edit()

    def _render_state(self) -> None:
        kind, payload = self._state
        if kind == "issue" and isinstance(payload, IssueDetail):
            self._render_issue(payload)
        elif kind == "error" and isinstance(payload, str):
            self._render_placeholder(
                f"Could not load this issue.\n{payload}\n\nPress r to retry.",
                error=True,
            )
        else:
            self._render_placeholder("Loading readme...")

    def _render_issue(self, detail: IssueDetail) -> None:
        self._update_header()
        placeholder = self.query_one("#readme-placeholder", Static)
        markdown = self.query_one("#readme-markdown", Markdown)
        if detail.markdown.strip():
            markdown.update(detail.markdown)
            markdown.display = True
            placeholder.display = False
            placeholder.remove_class("error")
        else:
            markdown.update("")
            markdown.display = False
            placeholder.set_class(False, "error")
            placeholder.update("This issue has no content yet.")
            placeholder.display = True
        self.call_after_refresh(self._reset_scroll)

    def _render_placeholder(self, text: str, *, error: bool = False) -> None:
        markdown = self.query_one("#readme-markdown", Markdown)
        placeholder = self.query_one("#readme-placeholder", Static)
        markdown.update("")
        markdown.display = False
        placeholder.set_class(error, "error")
        placeholder.update(text)
        placeholder.display = True
        self.call_after_refresh(self._reset_scroll)

    def _update_header(self) -> None:
        self.query_one("#readme-title", Static).update(issue_title(self.summary))
        self.query_one("#readme-meta", Static).update(self._meta_text(self.summary))

    def _reset_scroll(self) -> None:
        self.query_one("#readme-scroll", VerticalScroll).scroll_home(animate=False)

    @staticmethod
    def _meta_text(summary: IssueSummary) -> str:
        parts = [summary.id, summary.state.strip(), summary.priority.strip()]
        return " · ".join(part for part in parts if part)
