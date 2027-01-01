from __future__ import annotations

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.color import Color
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Click
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Markdown, Static

from .contracts import IssueDetail, IssueSummary, ProjectConfig
from .widgets import (
    due_urgency,
    issue_link,
    issue_title,
    priority_style,
    state_style,
    type_style,
)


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
        config: ProjectConfig | None = None,
    ) -> None:
        super().__init__(id="readme-overlay")
        self.summary = summary
        self.detail = detail
        self.config = config
        self._issue_url = ""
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
        self._update_header()
        self._render_state()
        self.query_one("#readme-scroll", VerticalScroll).focus()

    def refresh_theme(self) -> None:
        if self.is_mounted:
            self._update_header()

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

    def action_open_issue_link(self) -> None:
        if self._issue_url:
            self.app.open_url(self._issue_url)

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

    def _is_dark(self) -> bool:
        try:
            return bool(self.app.current_theme.dark)
        except Exception:
            return True

    def _theme_primary_color(self, *, dark: bool) -> str:
        fallback = "cyan" if dark else "#0969da"
        try:
            raw = self.app.get_css_variables().get("text-primary", "")
            if not raw:
                return fallback
            return Color.parse(raw).rich_color.name
        except Exception:
            return fallback

    def _update_header(self) -> None:
        self.query_one("#readme-title", Static).update(issue_title(self.summary))
        self.query_one("#readme-meta", Static).update(
            self._meta_text(self.summary, self.config)
        )

    def _reset_scroll(self) -> None:
        self.query_one("#readme-scroll", VerticalScroll).scroll_home(animate=False)

    def _meta_text(
        self,
        summary: IssueSummary,
        config: ProjectConfig | None = None,
    ) -> Text:
        dark = self._is_dark()
        id_color = self._theme_primary_color(dark=dark)
        muted_color = "#8a8a8a" if dark else "#656d76"
        label_color = id_color
        try:
            raw_primary = self.app.get_css_variables().get("text-primary", "")
            if raw_primary:
                label_color = Color.parse(raw_primary).with_alpha(0.65).hex6
        except Exception:
            pass
        sep = ("  ·  ", muted_color)
        label_style = Style(color=label_color, dim=True)

        def value_part(
            value: str,
            style: str | Style = "",
        ) -> tuple[str, str | Style]:
            text = value.strip()
            if not text:
                return ("—", f"italic {muted_color}")
            return (text, style or muted_color)

        due_text = summary.due.isoformat() if summary.due is not None else ""
        tier = due_urgency(summary.due)
        due_style = {
            "urgent": state_style("closed", dark=dark),
            "soon": state_style("in-progress", dark=dark),
            "later": state_style("open", dark=dark),
            "none": "",
        }[tier]

        tags = ", ".join(tag.strip() for tag in summary.tags if tag.strip())
        repo_url = config.repo_url if config is not None else ""
        link = (issue_link(repo_url, summary.id) if repo_url else summary.link).strip()
        self._issue_url = link
        link_style: str | Style = (
            Style(color=muted_color, meta={"@click": "screen.open_issue_link"})
            if link
            else ""
        )
        created = summary.date.isoformat() if summary.date is not None else ""
        updated = summary.updated.isoformat() if summary.updated is not None else ""

        def line_of(
            items: list[tuple[str, str, str | Style]],
        ) -> list[tuple[str, str | Style]]:
            parts: list[tuple[str, str | Style]] = []
            for index, (label, val, style) in enumerate(items):
                if index:
                    parts.append(sep)
                parts.append((f"{label}: ", label_style))
                parts.append(value_part(val, style))
            return parts

        row1 = line_of([
            ("Issue ID", summary.id, id_color),
            ("Status", summary.state, state_style(summary.state, dark=dark)),
            ("Priority", summary.priority, priority_style(summary.priority, dark=dark)),
            ("Type", summary.type, type_style(summary.type, dark=dark)),
            ("Due date", due_text, due_style),
        ])
        row2 = line_of([
            ("Tags", tags, ""),
            ("Created on", created, ""),
            ("Last Update", updated, ""),
        ])
        row3 = line_of([
            ("Issue link", link, link_style),
        ])
        return Text.assemble(*row1, "\n", *row2, "\n", *row3)
