from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.containers import Horizontal, HorizontalGroup, ItemGrid, Vertical, VerticalScroll
from textual.binding import Binding
from textual.message import Message
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Input,
    Markdown,
    Select,
    Static,
    TabbedContent,
    TabPane,
)
from textual.widgets._data_table import ColumnKey, RowDoesNotExist
from textual.widgets._footer import FooterKey

from .contracts import IssueDetail, IssueSummary, ProjectConfig

ALL_FILTER = "__all__"

STATE_STYLES = {
    "open": "yellow",
    "todo": "yellow",
    "to_do": "yellow",
    "in_progress": "blue",
    "in_review": "green",
    "blocked": "red",
    "done": "green",
    "closed": "green",
    "cancelled": "dim",
}

PRIORITY_STYLES = {
    "p0": "bold red",
    "p1": "red",
    "p2": "orange1",
    "p3": "yellow",
    "p4": "cyan",
    "highest": "bold red",
    "high": "red",
    "medium": "orange1",
    "low": "yellow",
    "lowest": "cyan",
}

PRIORITY_ORDER = {
    "p0": 0,
    "p1": 1,
    "p2": 2,
    "p3": 3,
    "p4": 4,
    "highest": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "lowest": 4,
}

ISSUE_TYPES = ("fix", "feature", "study")
ISSUE_SECTIONS = (
    ("overview", "Overview"),
    ("tasks", "Tasks"),
    ("research", "Research"),
    ("notes", "Notes"),
    ("references", "References"),
)
SECTION_ALIASES = {
    "overview": "Overview",
    "task": "Tasks",
    "tasks": "Tasks",
    "taks": "Tasks",
    "research": "Research",
    "note": "Notes",
    "notes": "Notes",
    "reference": "References",
    "references": "References",
    "refrences": "References",
}

SORT_OPTIONS = (
    ("Default", "default"),
    ("Date (newest)", "date_desc"),
    ("Date (oldest)", "date_asc"),
    ("Priority", "priority"),
    ("Status", "state"),
    ("Title", "title"),
    ("Issue ID", "key"),
)


def issue_title(issue: IssueSummary) -> str:
    return issue.title.strip() or "Untitled issue"


def split_issue_sections(markdown: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {
        title: [] for _, title in ISSUE_SECTIONS
    }
    preamble: list[str] = []
    current: str | None = None
    found = False
    for line in markdown.splitlines():
        match = re.match(r"^#{1,2}\s+(.*?)\s*#*\s*$", line)
        heading = None
        if match:
            raw = match.group(1).strip().rstrip(":").casefold()
            heading = SECTION_ALIASES.get(raw)
        if heading is not None:
            current = heading
            found = True
            continue
        if current is None:
            preamble.append(line)
        else:
            sections[current].append(line)
    result = {
        title: "\n".join(lines).strip() for title, lines in sections.items()
    }
    if not found:
        result["Overview"] = markdown.strip()
        return result
    preamble_text = "\n".join(preamble).strip()
    if not result["Overview"] and preamble_text:
        result["Overview"] = preamble_text
    return result


def fuzzy_match(query: str, text: str) -> bool:
    tokens = [token for token in query.casefold().split() if token]
    if not tokens:
        return True
    haystack = text.casefold()
    for token in tokens:
        position = 0
        for character in haystack:
            if character == token[position]:
                position += 1
                if position == len(token):
                    break
        if position != len(token):
            return False
    return True


def state_style(state: str) -> str:
    key = state.strip().lower().replace(" ", "_").replace("-", "_")
    return STATE_STYLES.get(key, "")


def priority_style(priority: str) -> str:
    key = priority.strip().lower()
    return PRIORITY_STYLES.get(key, "")


@dataclass(frozen=True, slots=True)
class FilterCriteria:
    state: str = ALL_FILTER
    priority: str = ALL_FILTER
    type: str = ALL_FILTER
    query: str = ""
    sort: str = "default"

    @property
    def active(self) -> bool:
        return (
            self.state != ALL_FILTER
            or self.priority != ALL_FILTER
            or self.type != ALL_FILTER
            or bool(self.query)
            or self.sort != "default"
        )


class FilterSelect(Select):
    def __init__(
        self,
        label: str,
        *,
        id: str,
        options: Sequence[tuple[str, str]] = (("All", ALL_FILTER),),
        prompt: str | None = None,
        shortcut: str | None = None,
    ) -> None:
        super().__init__(
            options=options,
            prompt=prompt or f"Select {label.lower()}",
            allow_blank=False,
            type_to_search=True,
            compact=True,
            id=id,
            classes="filter-select",
        )
        self.border_title = label
        if shortcut is not None:
            self.border_subtitle = f"({shortcut})"


class FilterStatic(Static):
    def __init__(self, label: str, *, id: str) -> None:
        super().__init__(
            "Loading...",
            id=id,
            classes="filter-static",
            markup=False,
        )
        self.label = label
        self.value = "Loading..."
        self.border_title = label

    def set_value(self, value: str | None) -> None:
        text = (value or "").strip()
        display = text or "Not set"
        self.value = display
        self.update(Text(display, style="" if text else "dim italic"))
        self.set_class(not text, "-empty")


class FilterInput(Input):
    def __init__(
        self,
        label: str,
        *,
        id: str,
        placeholder: str,
        shortcut: str | None = None,
    ) -> None:
        super().__init__(
            placeholder=placeholder,
            id=id,
            classes="filter-input",
        )
        self.border_title = label
        if shortcut is not None:
            self.border_subtitle = f"({shortcut})"


class FilterBar(Horizontal):
    class Changed(Message):
        pass

    class Submitted(Message):
        pass

    def __init__(self) -> None:
        super().__init__(id="filter-bar")

    def compose(self) -> ComposeResult:
        yield Static(
            "▀▀▀▀▀▀▀ ▀▀        ▀▀▀▀▀   ▀▀     ▀▀\n"
            "▀▀      ▀▀       ▀▀   ▀▀  ▀▀  ▀  ▀▀\n"
            "▀▀▀▀▀   ▀▀      ▀▀▀   ▀▀▀ ▀▀ ▀▀▀ ▀▀\n"
            "▀▀      ▀▀       ▀▀   ▀▀  ▀▀▀▀ ▀▀▀▀\n"
            "▀▀      ▀▀▀▀▀▀▀   ▀▀▀▀▀    ▀▀   ▀▀ ",
            id="filter-logo",
            classes="filter-logo",
            markup=False,
        )
        with Vertical(id="filter-fields"):
            with ItemGrid(classes="filter-row", id="filter-row-primary"):
                yield FilterStatic("Project", id="filter-project")
                yield FilterSelect("Status", id="filter-state", shortcut="f")
                yield FilterSelect("Priority", id="filter-priority", shortcut="p")
                yield FilterSelect(
                    "Type",
                    id="filter-type",
                    options=[
                        ("All", ALL_FILTER),
                        *((issue_type, issue_type) for issue_type in ISSUE_TYPES),
                    ],
                    prompt="Type",
                )
            with ItemGrid(classes="filter-row", id="filter-row-secondary"):
                yield FilterInput(
                    "Search",
                    id="filter-query",
                    placeholder="Fuzzy search issues...",
                    shortcut="s",
                )
                yield FilterSelect(
                    "Sort",
                    id="filter-sort",
                    options=SORT_OPTIONS,
                    prompt="Sort",
                    shortcut="t",
                )
                reset_frame = Vertical(classes="reset-frame", id="filter-reset-frame")
                reset_frame.border_subtitle = "(⇧r)"
                with reset_frame:
                    yield Button(
                        "Reset",
                        id="filter-reset",
                        classes="reset-button",
                        variant="warning",
                        flat=True,
                    )

    def populate(
        self,
        config: ProjectConfig,
        issues: Sequence[IssueSummary],
        *,
        states: Sequence[str] = (),
        priorities: Sequence[str] = (),
    ) -> None:
        self.query_one("#filter-project", FilterStatic).set_value(config.project)

        state_values = {
            issue.state.strip() for issue in issues if issue.state.strip()
        }
        state_values.update(state.strip() for state in states if state.strip())
        priority_values = {
            issue.priority.strip()
            for issue in issues
            if issue.priority.strip()
        }
        priority_values.update(
            priority.strip() for priority in priorities if priority.strip()
        )
        extra_types = sorted(
            {
                issue.type.strip()
                for issue in issues
                if issue.type.strip() and issue.type.strip() not in ISSUE_TYPES
            }
        )
        type_values = (*ISSUE_TYPES, *extra_types)
        states = tuple(sorted(state_values))
        priorities = tuple(sorted(priority_values))

        self._replace_options(
            self.query_one("#filter-state", Select),
            [("All", ALL_FILTER), *((state, state) for state in states)],
        )
        self._replace_options(
            self.query_one("#filter-priority", Select),
            [("All", ALL_FILTER), *((priority, priority) for priority in priorities)],
        )
        self._replace_options(
            self.query_one("#filter-type", Select),
            [("All", ALL_FILTER), *((issue_type, issue_type) for issue_type in type_values)],
        )

    def show_project_unavailable(self) -> None:
        self.query_one("#filter-project", FilterStatic).set_value("Unavailable")

    def focus_search(self) -> None:
        self.query_one("#filter-query", Input).focus()

    def focus_state(self) -> None:
        self.query_one("#filter-state", Select).focus()

    def focus_priority(self) -> None:
        self.query_one("#filter-priority", Select).focus()

    def focus_sort(self) -> None:
        self.query_one("#filter-sort", Select).focus()

    def criteria(self) -> FilterCriteria:
        return FilterCriteria(
            state=self._select_value(self.query_one("#filter-state", Select)),
            priority=self._select_value(self.query_one("#filter-priority", Select)),
            type=self._select_value(self.query_one("#filter-type", Select)),
            query=self.query_one("#filter-query", Input).value.strip(),
            sort=self._sort_value(),
        )

    def reset_filters(self) -> None:
        query = self.query_one("#filter-query", Input)
        with self.prevent(Input.Changed, Select.Changed):
            query.value = ""
            self.query_one("#filter-state", Select).value = ALL_FILTER
            self.query_one("#filter-priority", Select).value = ALL_FILTER
            self.query_one("#filter-type", Select).value = ALL_FILTER
            self.query_one("#filter-sort", Select).value = "default"
        query.remove_class("-invalid")

    @staticmethod
    def _replace_options(select: Select, options: Sequence[tuple[str, str]]) -> None:
        current = select.value if isinstance(select.value, str) else ALL_FILTER
        select.set_options(options)
        allowed = {value for _, value in options}
        select.value = current if current in allowed else ALL_FILTER

    @staticmethod
    def _select_value(select: Select) -> str:
        return select.value if isinstance(select.value, str) else ALL_FILTER

    def _sort_value(self) -> str:
        select = self.query_one("#filter-sort", Select)
        value = self._select_value(select)
        return "default" if value == ALL_FILTER else value

    @on(Select.Changed)
    def _on_select_changed(self, event: Select.Changed) -> None:
        event.stop()
        self.post_message(self.Changed())

    @on(Input.Changed)
    def _on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        self.post_message(self.Changed())

    @on(Input.Submitted)
    def _on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.post_message(self.Submitted())

    @on(Button.Pressed, "#filter-reset")
    def _on_reset_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.reset_filters()
        self.post_message(self.Submitted())


class FlowFooter(Footer):
    THEME_BINDING = Binding("d", "cycle_theme", "Theme")

    def compose(self) -> ComposeResult:
        yield from super().compose()
        if not self._bindings_ready:
            return
        with HorizontalGroup(id="footer-right"):
            binding = self.THEME_BINDING
            theme_key = FooterKey(
                binding.key,
                self.app.get_key_display(binding),
                binding.description,
                binding.action,
            )
            theme_key.id = "footer-theme"
            yield theme_key.data_bind(compact=Footer.compact)
            try:
                _node, binding, enabled, tooltip = self.screen.active_bindings[
                    self.app.COMMAND_PALETTE_BINDING
                ]
            except KeyError:
                pass
            else:
                palette_key = FooterKey(
                    binding.key,
                    self.app.get_key_display(binding),
                    binding.description,
                    binding.action,
                    disabled=not enabled,
                    tooltip=tooltip or binding.description,
                )
                palette_key.id = "footer-palette"
                yield palette_key.data_bind(compact=Footer.compact)


class IssueTable(DataTable):
    class IssueHighlighted(Message):
        def __init__(self, issue_id: str) -> None:
            super().__init__()
            self.issue_id = issue_id

    class IssueActivated(Message):
        def __init__(self, issue_id: str) -> None:
            super().__init__()
            self.issue_id = issue_id

    def __init__(self) -> None:
        super().__init__(
            id="issue-table",
            cursor_type="row",
            zebra_stripes=False,
        )
        self._issues: tuple[IssueSummary, ...] = ()
        self._selected_id: str | None = None
        self._compact = False
        self._show_type = False

    def set_issues(
        self,
        issues: Sequence[IssueSummary],
        selected_id: str | None = None,
    ) -> None:
        self._issues = tuple(issues)
        self._selected_id = selected_id
        self._rebuild()

    def select_issue(self, issue_id: str) -> bool:
        self._selected_id = issue_id
        try:
            index = self.get_row_index(issue_id)
        except RowDoesNotExist:
            return False
        if self.cursor_row != index:
            self.move_cursor(row=index, animate=False)
        return True

    def focus_table(self) -> None:
        self.focus()

    def on_resize(self) -> None:
        if not self._issues:
            return
        compact = self._is_compact()
        show_type = self._should_show_type()
        if compact != self._compact or show_type != self._show_type:
            self._rebuild()
            return
        self._update_summary_width()

    def _is_compact(self) -> bool:
        width = self.size.width or 52
        return width < 60

    def _should_show_type(self) -> bool:
        width = self.size.width or 52
        return not self._is_compact() and width >= 72

    def _rebuild(self) -> None:
        self.clear(columns=True)
        if not self._issues:
            return

        self._compact = self._is_compact()
        self._show_type = self._should_show_type()
        key_width, status_width = self._text_column_widths()

        self.add_column("Issue ID", key="key", width=key_width)
        self.add_column("Status", key="status", width=status_width)
        if not self._compact:
            self.add_column("Priority", key="priority", width=8)
        if self._show_type:
            self.add_column("Type", key="type", width=9)
        self.add_column("Due date", key="due", width=10)
        self.add_column("Summary", key="summary", width=self._summary_width())

        for issue in self._issues:
            cells: list[Text | str] = [
                Text(issue.id, style="cyan"),
                Text(issue.state.strip() or "—", style=state_style(issue.state)),
            ]
            if not self._compact:
                cells.append(
                    Text(
                        issue.priority.strip() or "—",
                        style=priority_style(issue.priority),
                    )
                )
            if self._show_type:
                cells.append(Text(issue.type.strip() or "—"))
            cells.append(
                Text(issue.due.isoformat() if issue.due is not None else "—")
            )
            cells.append(Text(issue_title(issue)))
            self.add_row(*cells, key=issue.id)

        if self._selected_id is not None:
            self.select_issue(self._selected_id)

    def _text_column_widths(self) -> tuple[int, int]:
        width = self.size.width or 52
        key_cap, state_cap = (8, 9) if width < 46 else (12, 11)
        key_width = min(
            key_cap,
            max(8, max((len(issue.id) for issue in self._issues), default=8)),
        )
        status_width = min(
            state_cap,
            max(6, max((len(issue.state.strip()) for issue in self._issues), default=6)),
        )
        return key_width, status_width

    def _summary_width(self) -> int:
        padding = 2 * self.cell_padding
        key_width, status_width = self._text_column_widths()
        fixed = padding + key_width + padding + status_width + padding
        if not self._compact:
            fixed += 8 + padding
        if self._show_type:
            fixed += 9 + padding
        fixed += 10 + padding
        available = (self.size.width or 52) - fixed - padding - 1
        return max(8, available)

    def _update_summary_width(self) -> None:
        column = self.columns.get(ColumnKey("summary"))
        if column is None:
            return
        width = self._summary_width()
        if column.width == width and not column.auto_width:
            return
        column.width = width
        column.auto_width = False
        self.refresh(layout=True)

    def _post_selected_message(self) -> None:
        pass

    def action_select_cursor(self) -> None:
        self._set_hover_cursor(False)
        self._activate_cursor_row()

    async def _on_click(self, event: events.Click) -> None:
        row_index = event.style.meta.get("row")
        await super()._on_click(event)
        if not isinstance(row_index, int) or not 0 <= row_index < len(self.ordered_rows):
            return
        row_key = self.ordered_rows[row_index].key
        self._post_highlight(row_key)
        self._post_activation(row_key)

    def action_cursor_up(self) -> None:
        before = self.cursor_row
        super().action_cursor_up()
        if self.cursor_row != before:
            self._highlight_cursor_row()

    def action_cursor_down(self) -> None:
        before = self.cursor_row
        super().action_cursor_down()
        if self.cursor_row != before:
            self._highlight_cursor_row()

    def action_page_up(self) -> None:
        before = self.cursor_row
        super().action_page_up()
        if self.cursor_row != before:
            self._highlight_cursor_row()

    def action_page_down(self) -> None:
        before = self.cursor_row
        super().action_page_down()
        if self.cursor_row != before:
            self._highlight_cursor_row()

    def action_scroll_top(self) -> None:
        before = self.cursor_row
        super().action_scroll_top()
        if self.cursor_row != before:
            self._highlight_cursor_row()

    def action_scroll_bottom(self) -> None:
        before = self.cursor_row
        super().action_scroll_bottom()
        if self.cursor_row != before:
            self._highlight_cursor_row()

    def _highlight_cursor_row(self) -> None:
        if not self._issues or not 0 <= self.cursor_row < len(self.ordered_rows):
            return
        self._post_highlight(self.ordered_rows[self.cursor_row].key)

    def _activate_cursor_row(self) -> None:
        if not self._issues or not 0 <= self.cursor_row < len(self.ordered_rows):
            return
        self._post_activation(self.ordered_rows[self.cursor_row].key)

    def _post_highlight(self, row_key: object) -> None:
        value = getattr(row_key, "value", None)
        if value is not None:
            self.post_message(self.IssueHighlighted(str(value)))

    def _post_activation(self, row_key: object) -> None:
        value = getattr(row_key, "value", None)
        if value is not None:
            self.post_message(self.IssueActivated(str(value)))


class IssueTablePane(Vertical):
    def __init__(self) -> None:
        super().__init__(id="search-results-container")
        self.border_title = "All Issues"

    def compose(self) -> ComposeResult:
        yield IssueTable()
        yield Static(
            "Loading issues...",
            id="issue-table-placeholder",
            classes="pane-placeholder",
            markup=False,
        )

    def on_mount(self) -> None:
        self.show_placeholder("Loading issues...")

    def set_subtitle(self, text: str) -> None:
        self.border_subtitle = f"{text} (i)" if text else "(i)"

    def show_placeholder(self, text: str) -> None:
        table = self.query_one(IssueTable)
        placeholder = self.query_one("#issue-table-placeholder", Static)
        table.display = False
        placeholder.update(text)
        placeholder.display = True

    def show_issues(
        self,
        issues: Sequence[IssueSummary],
        selected_id: str | None = None,
    ) -> None:
        table = self.query_one(IssueTable)
        placeholder = self.query_one("#issue-table-placeholder", Static)
        if issues:
            table.set_issues(issues, selected_id=selected_id)
            placeholder.display = False
            table.display = True
            return
        table.set_issues(())
        table.display = False
        placeholder.update("No issues match these filters.")
        placeholder.display = True

    def select_issue(self, issue_id: str) -> bool:
        return self.query_one(IssueTable).select_issue(issue_id)

    def focus_table(self) -> None:
        self.query_one(IssueTable).focus_table()


class DetailField(Static):
    def __init__(
        self,
        label: str,
        *,
        field_id: str,
        span: int = 1,
        link: bool = False,
    ) -> None:
        super().__init__(
            Text("—", style="dim italic"),
            id=field_id,
            classes=f"detail-field cols-{span} detail-readonly",
            markup=False,
        )
        self.label = label
        self.value = "—"
        self.border_title = label
        self._link = link
        self._url = ""

    def set_value(self, value: str | None, *, style: str = "") -> None:
        text = (value or "").strip()
        display = text or "—"
        self.value = display
        self._url = text if self._link else ""
        if text:
            self.update(Text(text, style=style))
        else:
            self.update(Text("—", style="dim italic"))
        self.set_class(not text, "-empty")
        self.set_class(bool(self._url), "detail-link")

    def on_click(self) -> None:
        if self._url:
            self.app.open_url(self._url)


class DetailSelect(Select):
    def __init__(
        self,
        label: str,
        *,
        field_id: str,
        span: int = 1,
        shortcut: str | None = None,
    ) -> None:
        super().__init__(
            options=(("—", ""),),
            prompt=f"Select {label.lower()}",
            allow_blank=False,
            type_to_search=True,
            compact=True,
            id=field_id,
            classes=f"detail-field cols-{span} detail-select",
        )
        self.label = label
        self.border_title = label
        if shortcut is not None:
            self.border_subtitle = f"({shortcut})"

    def set_choices(self, values: Sequence[str], current: str) -> None:
        options = list(dict.fromkeys(value.strip() for value in values if value.strip()))
        current = current.strip()
        if current and current not in options:
            options.append(current)
        elif not current:
            options.insert(0, "")
        if not options:
            options = [""]
        with self.prevent(Select.Changed):
            self.set_options([(value or "—", value) for value in options])
            self.value = current


class DetailInput(Input):
    def __init__(
        self,
        label: str,
        *,
        field_id: str,
        span: int = 1,
        placeholder: str = "",
    ) -> None:
        super().__init__(
            placeholder=placeholder,
            id=field_id,
            classes=f"detail-field cols-{span} detail-input",
        )
        self.label = label
        self.border_title = label


class IssueDetailsPane(Vertical):
    class FieldChanged(Message):
        def __init__(
            self,
            issue_id: str,
            field: str,
            value: str | date | None,
        ) -> None:
            super().__init__()
            self.issue_id = issue_id
            self.field = field
            self.value = value

    class FieldInvalid(Message):
        def __init__(self, issue_id: str, field: str, message: str) -> None:
            super().__init__()
            self.issue_id = issue_id
            self.field = field
            self.message = message

    class DetailRequested(Message):
        def __init__(self, issue_id: str) -> None:
            super().__init__()
            self.issue_id = issue_id

    def __init__(self) -> None:
        super().__init__(id="issue-details-pane")
        self.border_title = "Issue"
        self.current_summary: IssueSummary | None = None
        self._config: ProjectConfig | None = None
        self.values: dict[str, str] = {}
        self._busy = False
        self._detail: IssueDetail | None = None
        self._section_loading = False
        self._section_error: str | None = None
        self._requested_issue_id: str | None = None

    def compose(self) -> ComposeResult:
        yield Static(
            "Select a work item to view its details.",
            id="details-placeholder",
            classes="pane-placeholder",
            markup=False,
        )
        with TabbedContent(id="issue-tabs"):
            with TabPane("Metadata", id="tab-metadata"):
                with VerticalScroll(id="details-scroll"):
                    with ItemGrid(id="issue-details-form", stretch_height=False):
                        yield DetailField("Summary", field_id="detail-summary", span=3)
                        yield DetailField("Issue ID", field_id="detail-issue-id")
                        yield DetailSelect(
                            "Status",
                            field_id="detail-status",
                            shortcut="⇧f",
                        )
                        yield DetailSelect(
                            "Priority",
                            field_id="detail-priority",
                            shortcut="⇧p",
                        )
                        yield DetailSelect("Type", field_id="detail-type")
                        yield DetailField("Tags", field_id="detail-tags", span=2)
                        yield DetailField("Author", field_id="detail-author")
                        yield DetailField("Created on", field_id="detail-created")
                        yield DetailField("Last Update", field_id="detail-updated")
                        yield DetailInput(
                            "Due date",
                            field_id="detail-due",
                            placeholder="YYYY-MM-DD",
                        )
                        yield DetailInput(
                            "Issue link",
                            field_id="detail-issue-link",
                            span=2,
                            placeholder="https://...",
                        )
                        yield DetailField(
                            "Repository",
                            field_id="detail-repository",
                            span=3,
                            link=True,
                        )
            for key, title in ISSUE_SECTIONS:
                with TabPane(title, id=f"tab-{key}"):
                    with VerticalScroll(
                        id=f"section-{key}-scroll",
                        classes="section-scroll",
                    ):
                        yield Markdown(
                            "",
                            id=f"section-{key}",
                            classes="section-markdown",
                        )
                        yield Static(
                            "",
                            id=f"section-{key}-placeholder",
                            classes="section-placeholder",
                            markup=False,
                        )

    def on_mount(self) -> None:
        self.show_placeholder("Select a work item to view its details.")

    def show_placeholder(self, text: str, *, error: bool = False) -> None:
        self.current_summary = None
        self.values = {}
        self._detail = None
        self._section_loading = False
        self._section_error = None
        self._requested_issue_id = None
        self.set_busy(False)
        placeholder = self.query_one("#details-placeholder", Static)
        placeholder.set_class(error, "error")
        placeholder.update(text)
        placeholder.display = True
        self.query_one("#issue-tabs", TabbedContent).display = False
        self.query_one("#details-scroll", VerticalScroll).display = False

    def show_issue(
        self,
        summary: IssueSummary,
        config: ProjectConfig,
        *,
        states: Sequence[str] = (),
        priorities: Sequence[str] = (),
        detail: IssueDetail | None = None,
    ) -> None:
        self.current_summary = summary
        self._detail = detail
        self._section_loading = False
        self._section_error = None
        self._requested_issue_id = (
            summary.id if detail is not None else None
        )
        self.set_busy(False)
        self._config = config

        placeholder = self.query_one("#details-placeholder", Static)
        placeholder.set_class(False, "error")
        placeholder.display = False
        self.query_one("#issue-tabs", TabbedContent).display = True
        scroll = self.query_one("#details-scroll", VerticalScroll)
        scroll.display = True

        tags = ", ".join(tag.strip() for tag in summary.tags if tag.strip())
        fields = [
            ("Summary", "detail-summary", issue_title(summary), ""),
            ("Issue ID", "detail-issue-id", summary.id, ""),
            ("Tags", "detail-tags", tags, ""),
            ("Author", "detail-author", config.author, ""),
            (
                "Created on",
                "detail-created",
                summary.date.isoformat() if summary.date is not None else "",
                "",
            ),
            (
                "Last Update",
                "detail-updated",
                summary.updated.isoformat() if summary.updated is not None else "",
                "",
            ),
            ("Repository", "detail-repository", config.repo_url, ""),
        ]
        values: dict[str, str] = {}
        for label, field_id, value, style in fields:
            field = self.query_one(f"#{field_id}", DetailField)
            field.set_value(value, style=style)
            values[label] = field.value

        issue_link_input = self.query_one("#detail-issue-link", DetailInput)
        issue_link_input.value = summary.link
        issue_link_input.remove_class("-invalid")

        self.query_one("#detail-status", DetailSelect).set_choices(
            states,
            summary.state,
        )
        self.query_one("#detail-priority", DetailSelect).set_choices(
            priorities,
            summary.priority,
        )
        self.query_one("#detail-type", DetailSelect).set_choices(
            ISSUE_TYPES,
            summary.type,
        )
        due_input = self.query_one("#detail-due", DetailInput)
        due_input.value = summary.due.isoformat() if summary.due is not None else ""
        due_input.remove_class("-invalid")
        values["Status"] = summary.state.strip() or "—"
        values["Priority"] = summary.priority.strip() or "—"
        values["Type"] = summary.type.strip() or "—"
        values["Due date"] = summary.due.isoformat() if summary.due is not None else "—"
        values["Issue link"] = summary.link or "—"
        self.values = values

        self._render_sections()
        self.call_after_refresh(self._reset_scroll)
        self._request_active_section()

    def set_issue_detail(self, detail: IssueDetail) -> None:
        summary = self.current_summary
        if summary is None or summary.id != detail.summary.id:
            return
        self._detail = detail
        self._section_loading = False
        self._section_error = None
        self._requested_issue_id = summary.id
        self._render_sections()

    def show_section_loading(self) -> None:
        self._section_loading = True
        self._section_error = None
        self._render_sections()

    def show_section_error(self, message: str) -> None:
        self._section_loading = False
        self._section_error = message
        self._requested_issue_id = None
        self._render_sections()

    def _request_active_section(self) -> None:
        summary = self.current_summary
        if summary is None:
            return
        tabbed = self.query_one("#issue-tabs", TabbedContent)
        if tabbed.active == "tab-metadata":
            return
        if self._detail is not None:
            return
        if self._requested_issue_id == summary.id:
            return
        self._requested_issue_id = summary.id
        self._section_loading = True
        self._section_error = None
        self._render_sections()
        self.post_message(self.DetailRequested(summary.id))

    def _render_sections(self) -> None:
        sections = (
            split_issue_sections(self._detail.markdown)
            if self._detail is not None
            else {title: "" for _, title in ISSUE_SECTIONS}
        )
        for key, title in ISSUE_SECTIONS:
            markdown = self.query_one(f"#section-{key}", Markdown)
            placeholder = self.query_one(
                f"#section-{key}-placeholder",
                Static,
            )
            content = sections[title]
            if self._detail is not None:
                if content:
                    markdown.update(content)
                    markdown.display = True
                    placeholder.display = False
                    placeholder.set_class(False, "error")
                else:
                    markdown.update("")
                    markdown.display = False
                    placeholder.set_class(False, "error")
                    placeholder.update(f"No {title.lower()} yet.")
                    placeholder.display = True
            elif self._section_error is not None:
                markdown.update("")
                markdown.display = False
                placeholder.set_class(True, "error")
                placeholder.update(
                    f"Could not load issue content.\n{self._section_error}"
                )
                placeholder.display = True
            elif self._section_loading:
                markdown.update("")
                markdown.display = False
                placeholder.set_class(False, "error")
                placeholder.update("Loading issue content...")
                placeholder.display = True
            else:
                markdown.update("")
                markdown.display = False
                placeholder.set_class(False, "error")
                placeholder.update(f"No {title.lower()} loaded.")
                placeholder.display = True

    @on(TabbedContent.TabActivated, "#issue-tabs")
    def _on_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        event.stop()
        if event.pane is not None and event.pane.id == "tab-metadata":
            return
        self._request_active_section()

    def _activate_metadata(self) -> None:
        tabbed = self.query_one("#issue-tabs", TabbedContent)
        if tabbed.active != "tab-metadata":
            tabbed.active = "tab-metadata"

    def focus_status(self) -> None:
        self._activate_metadata()
        self.query_one("#detail-status", DetailSelect).focus()

    def focus_priority(self) -> None:
        self._activate_metadata()
        self.query_one("#detail-priority", DetailSelect).focus()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.query_one("#detail-status", DetailSelect).disabled = busy
        self.query_one("#detail-priority", DetailSelect).disabled = busy
        self.query_one("#detail-type", DetailSelect).disabled = busy
        self.query_one("#detail-due", DetailInput).disabled = busy
        self.query_one("#detail-issue-link", DetailInput).disabled = busy

    @on(Select.Changed, "#detail-status")
    @on(Select.Changed, "#detail-priority")
    @on(Select.Changed, "#detail-type")
    def _on_detail_select_changed(self, event: Select.Changed) -> None:
        event.stop()
        summary = self.current_summary
        if summary is None or self._busy:
            return
        fields = {
            "detail-status": "state",
            "detail-priority": "priority",
            "detail-type": "type",
        }
        field = fields[event.select.id or ""]
        if field == "state":
            current = summary.state
        elif field == "priority":
            current = summary.priority
        else:
            current = summary.type
        value = event.value if isinstance(event.value, str) else ""
        if value.strip() == current.strip():
            return
        self.post_message(self.FieldChanged(summary.id, field, value.strip()))

    @on(Input.Submitted, "#detail-due")
    def _on_due_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        summary = self.current_summary
        if summary is None or self._busy:
            return
        raw = event.input.value.strip()
        if not raw:
            due: date | None = None
        else:
            try:
                due = date.fromisoformat(raw)
            except ValueError:
                event.input.add_class("-invalid")
                self.post_message(
                    self.FieldInvalid(
                        summary.id,
                        "due",
                        "Invalid due date - use YYYY-MM-DD.",
                    )
                )
                return
        event.input.remove_class("-invalid")
        if due == summary.due:
            event.input.value = due.isoformat() if due is not None else ""
            return
        self.post_message(self.FieldChanged(summary.id, "due", due))

    @on(Input.Changed, "#detail-due")
    def _on_due_changed(self, event: Input.Changed) -> None:
        event.input.remove_class("-invalid")

    @on(Input.Submitted, "#detail-issue-link")
    def _on_issue_link_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        summary = self.current_summary
        if summary is None or self._busy:
            return
        raw = event.input.value.strip()
        if not raw:
            link: str = ""
        else:
            link = raw
        if link and link != summary.link:
            config = self._config
            if config is not None and config.repo_url:
                expected = f"{config.repo_url.rstrip('/')}/issues/{summary.id}"
                if link != expected:
                    event.input.add_class("-invalid")
                    self.post_message(
                        self.FieldInvalid(
                            summary.id,
                            "link",
                            f"Link must match {expected}",
                        )
                    )
                    return
        event.input.remove_class("-invalid")
        if link == summary.link:
            event.input.value = link
            return
        self.post_message(self.FieldChanged(summary.id, "link", link))

    @on(Input.Changed, "#detail-issue-link")
    def _on_issue_link_changed(self, event: Input.Changed) -> None:
        event.input.remove_class("-invalid")

    def _reset_scroll(self) -> None:
        self.query_one("#details-scroll", VerticalScroll).scroll_home(animate=False)
