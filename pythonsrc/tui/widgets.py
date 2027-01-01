from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.containers import Horizontal, HorizontalGroup, ItemGrid, Vertical, VerticalScroll
from textual.binding import Binding
from textual.color import Color
from textual.message import Message
from textual.strip import Strip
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
from textual.widgets._select import SelectCurrent
from textual.widgets._tabbed_content import ContentTabs

from .contracts import IssueDetail, IssueSummary, ProjectConfig

ALL_FILTER = "__all__"

EXACT_GREEN = "rgb(0,255,0)"
EXACT_RED = "rgb(255,0,0)"
ORANGE = "rgb(255,140,0)"

DUE_URGENT_DAYS = 7
DUE_SOON_DAYS = 15

# (inactive_bg, active_bg) matched per urgency tier
DUE_ROW_BACKGROUNDS = {
    "urgent": ("rgb(48,16,16)", "rgb(88,26,26)"),   # mute red -> brighter red
    "soon": ("rgb(52,32,12)", "rgb(92,54,18)"),     # mute orange -> brighter orange
    "later": ("rgb(14,44,20)", "rgb(26,78,34)"),    # mute green -> brighter green
    "none": ("", "rgb(56,56,60)"),                  # uncolored -> neutral grey active
}

# GitHub Primer-inspired light mode colors
DUE_ROW_BACKGROUNDS_LIGHT = {
    "urgent": ("#ffd7d5", "#ffaca7"),               # mute red -> brighter red
    "soon": ("#ffe2c0", "#ffc078"),                 # mute orange -> brighter orange
    "later": ("#bdf2ca", "#82e098"),                # mute green -> brighter green
    "none": ("", "#d8dee4"),                        # uncolored -> GitHub light neutral active
}

STATE_STYLES = {
    "open": EXACT_GREEN,
    "todo": "yellow",
    "to_do": "yellow",
    "in_progress": ORANGE,
    "in_review": "cyan",
    "blocked": EXACT_RED,
    "done": EXACT_GREEN,
    "closed": EXACT_RED,
    "cancelled": "dim",
}

STATE_STYLES_LIGHT = {
    "open": "#1a7f37",
    "todo": "#9a6700",
    "to_do": "#9a6700",
    "in_progress": "#bc4c00",
    "in_review": "#0969da",
    "blocked": "#cf222e",
    "done": "#1a7f37",
    "closed": "#cf222e",
    "cancelled": "#656d76",
}

PRIORITY_STYLES = {
    "p0": EXACT_RED,
    "p1": EXACT_RED,
    "p2": ORANGE,
    "p3": EXACT_GREEN,
    "p4": "cyan",
    "highest": f"bold {EXACT_RED}",
    "high": EXACT_RED,
    "medium": ORANGE,
    "low": EXACT_GREEN,
    "lowest": "cyan",
}

PRIORITY_STYLES_LIGHT = {
    "p0": "#cf222e",
    "p1": "#cf222e",
    "p2": "#bc4c00",
    "p3": "#1a7f37",
    "p4": "#0969da",
    "highest": "bold #cf222e",
    "high": "#cf222e",
    "medium": "#bc4c00",
    "low": "#1a7f37",
    "lowest": "#0969da",
}

TYPE_STYLES = {
    "fix": "rgb(255,20,110)",
    "feature": "rgb(56,189,248)",
    "study": "rgb(253,224,71)",
}

TYPE_STYLES_LIGHT = {
    "fix": "#b30059",
    "feature": "#0969da",
    "study": "#9a6700",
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


def issue_link(repo_url: str, issue_id: str) -> str:
    base = repo_url.strip().rstrip("/")
    key = issue_id.strip()
    if not base or not key:
        return ""
    return f"{base}/issues/{key}"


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


_WORD_RE = re.compile(r"[a-z0-9]+")


def _subsequence_gaps(token: str, word: str) -> int | None:
    if len(token) < 2 or token.isdigit() or len(token) > len(word):
        return None
    if token[0] != word[0]:
        return None
    position = 0
    last_match = -1
    skipped = 0
    for index, character in enumerate(word):
        if character == token[position]:
            if last_match >= 0:
                skipped += index - last_match - 1
            last_match = index
            position += 1
            if position == len(token):
                return skipped
    return None


def _score_token_in_field(
    token: str,
    text: str,
    *,
    allow_subsequence: bool = True,
) -> float | None:
    raw_query = token.casefold().strip()
    if not raw_query:
        return None
    stripped_query = raw_query.lstrip("#")
    candidates = (raw_query, stripped_query) if stripped_query and stripped_query != raw_query else (raw_query,)

    haystack = text.casefold().strip()
    if not haystack:
        return None
    normalized_haystack = re.sub(r"[-_]+", " ", haystack)
    words = _WORD_RE.findall(haystack)

    best: float | None = None

    def consider(score: float) -> None:
        nonlocal best
        if best is None or score > best:
            best = score

    for query in candidates:
        normalized_query = re.sub(r"[-_]+", " ", query)
        if query == haystack or normalized_query == normalized_haystack:
            consider(1000.0)
            continue
        if len(query) >= 2 and (
            query in haystack or normalized_query in normalized_haystack
        ):
            if haystack.startswith(query) or normalized_haystack.startswith(normalized_query):
                consider(750.0 - min(len(haystack) - len(query), 100) * 0.1)
            else:
                consider(450.0)
        for word in words:
            if query == word:
                consider(800.0)
            elif word.startswith(query):
                consider(650.0 - min(len(word) - len(query), 50) * 0.5)
            elif len(query) >= 2 and query in word:
                consider(420.0 - min(len(word) - len(query), 50) * 0.5)
            elif allow_subsequence:
                skipped = _subsequence_gaps(query, word)
                if skipped is not None and skipped <= max(2, len(query)):
                    consider(max(120.0, 300.0 - skipped * 40.0 - (len(word) - len(query)) * 2.0))
    return best


def fuzzy_score_fields(
    query: str,
    fields: Sequence[tuple[str, float, bool]],
) -> float | None:
    tokens = [token for token in query.casefold().split() if token]
    if not tokens:
        return 0.0
    total = 0.0
    for token in tokens:
        best_token: float | None = None
        for text, weight, allow_subsequence in fields:
            score = _score_token_in_field(
                token,
                text,
                allow_subsequence=allow_subsequence,
            )
            if score is None:
                continue
            weighted = score * weight
            if best_token is None or weighted > best_token:
                best_token = weighted
        if best_token is None:
            return None
        total += best_token
    return total


def fuzzy_match(query: str, text: str) -> bool:
    return fuzzy_score_fields(query, ((text, 1.0, True),)) is not None


def state_style(state: str, *, dark: bool = True) -> str:
    key = state.strip().lower().replace(" ", "_").replace("-", "_")
    palette = STATE_STYLES if dark else STATE_STYLES_LIGHT
    return palette.get(key, "")


def priority_style(priority: str, *, dark: bool = True) -> str:
    key = priority.strip().lower()
    palette = PRIORITY_STYLES if dark else PRIORITY_STYLES_LIGHT
    return palette.get(key, "")


def type_style(issue_type: str, *, dark: bool = True) -> str:
    key = issue_type.strip().lower().replace(" ", "_").replace("-", "_")
    palette = TYPE_STYLES if dark else TYPE_STYLES_LIGHT
    return palette.get(key, "")


def due_row_backgrounds(*, dark: bool = True) -> dict[str, tuple[str, str]]:
    return DUE_ROW_BACKGROUNDS if dark else DUE_ROW_BACKGROUNDS_LIGHT


def due_urgency(due: date | None, *, today: date | None = None) -> str:
    if due is None:
        return "none"
    current = today if today is not None else date.today()
    days = (due - current).days
    if days < DUE_URGENT_DAYS:
        return "urgent"
    if days <= DUE_SOON_DAYS:
        return "soon"
    return "later"


def due_sort_key(
    issue: IssueSummary,
    *,
    today: date | None = None,
) -> tuple[int, int, str]:
    if issue.due is None:
        return (3, 0, issue.id)
    current = today if today is not None else date.today()
    days = (issue.due - current).days
    if days < DUE_URGENT_DAYS:
        tier = 0
    elif days <= DUE_SOON_DAYS:
        tier = 1
    else:
        tier = 2
    return (tier, days, issue.id)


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
                yield FilterSelect("Status", id="filter-state", shortcut="u")
                yield FilterSelect("Priority", id="filter-priority", shortcut="p")
                yield FilterSelect(
                    "Type",
                    id="filter-type",
                    options=[
                        ("All", ALL_FILTER),
                        *((issue_type, issue_type) for issue_type in ISSUE_TYPES),
                    ],
                    prompt="Type",
                    shortcut="t",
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
                    shortcut="f",
                )
                reset_frame = Vertical(classes="reset-frame", id="filter-reset-frame")
                reset_frame.border_subtitle = "(↑r)"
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

    def focus_type(self) -> None:
        self.query_one("#filter-type", Select).focus()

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
    THEME_BINDING = Binding("d", "cycle_theme", "Themes")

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
            cursor_foreground_priority="renderable",
            cursor_background_priority="renderable",
        )
        self._issues: tuple[IssueSummary, ...] = ()
        self._row_urgency: dict[str, str] = {}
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

    def _is_dark(self) -> bool:
        try:
            return bool(self.app.current_theme.dark)
        except Exception:
            return True

    def _theme_id_style(self, *, dark: bool) -> str:
        fallback = "cyan" if dark else "#0969da"
        try:
            raw = self.app.get_css_variables().get("text-primary", "")
            if not raw:
                return fallback
            return Color.parse(raw).rich_color.name
        except Exception:
            return fallback

    def refresh_theme(self) -> None:
        if not self._issues:
            return
        self._rebuild()

    def _rebuild(self) -> None:
        self.clear(columns=True)
        self._row_urgency = {}
        if not self._issues:
            return

        self._compact = self._is_compact()
        self._show_type = self._should_show_type()
        key_width, status_width = self._text_column_widths()
        today = date.today()
        dark = self._is_dark()
        id_style = self._theme_id_style(dark=dark)

        self.add_column("Issue ID", key="key", width=key_width)
        self.add_column("Status", key="status", width=status_width)
        if not self._compact:
            self.add_column("Priority", key="priority", width=8)
        if self._show_type:
            self.add_column("Type", key="type", width=9)
        self.add_column("Due date", key="due", width=10)
        self.add_column("Summary", key="summary", width=self._summary_width())

        for issue in self._issues:
            self._row_urgency[issue.id] = due_urgency(issue.due, today=today)
            cells: list[Text | str] = [
                Text(issue.id, style=id_style),
                Text(
                    issue.state.strip() or "—",
                    style=state_style(issue.state, dark=dark),
                ),
            ]
            if not self._compact:
                cells.append(
                    Text(
                        issue.priority.strip() or "—",
                        style=priority_style(issue.priority, dark=dark),
                    )
                )
            if self._show_type:
                cells.append(
                    Text(
                        issue.type.strip() or "—",
                        style=type_style(issue.type, dark=dark),
                    )
                )
            cells.append(
                Text(issue.due.isoformat() if issue.due is not None else "—")
            )
            cells.append(Text(issue_title(issue)))
            self.add_row(*cells, key=issue.id)

        if self._selected_id is not None:
            self.select_issue(self._selected_id)

    def _render_line(self, y: int, x1: int, x2: int, base_style: Style) -> Strip:
        strip = super()._render_line(y, x1, x2, base_style)
        try:
            row_key, _ = self._get_offsets(y)
        except LookupError:
            return strip
        if row_key == self._header_row_key:
            return strip
        row_id = str(getattr(row_key, "value", ""))
        tier = self._row_urgency.get(row_id, "none")
        try:
            row_index = self._row_locations.get(row_key)
        except KeyError:
            row_index = None
        is_active = row_index is not None and row_index == self.cursor_row
        inactive_bg, active_bg = due_row_backgrounds(dark=self._is_dark())[tier]
        row_bg = active_bg if is_active else inactive_bg
        if not row_bg and not active_bg:
            return strip
        row_bg_style = Style(bgcolor=row_bg) if row_bg else Style.null()
        id_bg_style = Style(bgcolor=active_bg) if active_bg else row_bg_style
        segments = []
        for seg in strip._segments:
            style = seg.style or Style.null()
            if (
                not is_active
                and style.meta.get("column") == 0
                and not style.meta.get("out_of_bounds")
                and active_bg
            ):
                segments.append(Segment(seg.text, style + id_bg_style))
            elif row_bg:
                segments.append(Segment(seg.text, style + row_bg_style))
            else:
                segments.append(seg)
        return Strip(segments, strip.cell_length)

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
        self.border_subtitle = f"{text} (a)" if text else "(a)"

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

    def refresh_theme(self) -> None:
        self.query_one(IssueTable).refresh_theme()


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
        style_for: Callable[[str], str] | None = None,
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
        self._style_for = style_for
        if shortcut is not None:
            self.border_subtitle = f"({shortcut})"

    def _is_dark(self) -> bool:
        try:
            return bool(self.app.current_theme.dark)
        except Exception:
            return True

    def format_value(self, value: str) -> Text:
        text = value.strip()
        if not text:
            return Text("—", style="dim italic")
        style = (
            self._style_for(text, dark=self._is_dark())
            if self._style_for is not None
            else ""
        )
        return Text(text, style=style)

    def sync_current_style(self, value: str | None = None) -> None:
        current = value if value is not None else (
            self.value if isinstance(self.value, str) else ""
        )
        formatted = self.format_value(current)
        if self.is_mounted:
            self.query_one(SelectCurrent).update(formatted)
        parsed = Style.parse(formatted.style) if formatted.style else None
        rich_color = parsed.color if parsed is not None else None
        if rich_color is not None:
            if rich_color.triplet is not None:
                r, g, b = rich_color.triplet
                border_color: Color | str = Color(r, g, b)
            else:
                border_color = Color.from_rich_color(rich_color)
            self.styles.border = ("round", border_color)
        else:
            self.styles.border = None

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
            self.set_options([(self.format_value(value), value) for value in options])
            self.value = current
            self.sync_current_style(current)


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
        self.border_subtitle = "(i)"
        self.current_summary: IssueSummary | None = None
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
                            shortcut="↑u",
                            style_for=state_style,
                        )
                        yield DetailSelect(
                            "Priority",
                            field_id="detail-priority",
                            shortcut="↑p",
                            style_for=priority_style,
                        )
                        yield DetailSelect(
                            "Type",
                            field_id="detail-type",
                            shortcut="↑t",
                            style_for=type_style,
                        )
                        yield DetailField("Tags", field_id="detail-tags", span=2)
                        yield DetailField("Author", field_id="detail-author")
                        yield DetailField("Created on", field_id="detail-created")
                        yield DetailField("Last Update", field_id="detail-updated")
                        yield DetailInput(
                            "Due date",
                            field_id="detail-due",
                            placeholder="YYYY-MM-DD",
                        )
                        yield DetailField(
                            "Issue link",
                            field_id="detail-issue-link",
                            span=2,
                            link=True,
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
            (
                "Issue link",
                "detail-issue-link",
                issue_link(config.repo_url, summary.id),
                "",
            ),
            ("Repository", "detail-repository", config.repo_url, ""),
        ]
        values: dict[str, str] = {}
        for label, field_id, value, style in fields:
            field = self.query_one(f"#{field_id}", DetailField)
            field.set_value(value, style=style)
            values[label] = field.value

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

    def focus_tabs(self) -> None:
        self.query_one("#issue-tabs ContentTabs", ContentTabs).focus()

    def focus_status(self) -> None:
        self._activate_metadata()
        self.query_one("#detail-status", DetailSelect).focus()

    def focus_priority(self) -> None:
        self._activate_metadata()
        self.query_one("#detail-priority", DetailSelect).focus()

    def focus_type(self) -> None:
        self._activate_metadata()
        self.query_one("#detail-type", DetailSelect).focus()

    def refresh_theme(
        self,
        *,
        states: Sequence[str] = (),
        priorities: Sequence[str] = (),
    ) -> None:
        summary = self.current_summary
        if summary is None:
            return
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

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.query_one("#detail-status", DetailSelect).disabled = busy
        self.query_one("#detail-priority", DetailSelect).disabled = busy
        self.query_one("#detail-type", DetailSelect).disabled = busy
        self.query_one("#detail-due", DetailInput).disabled = busy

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
        if isinstance(event.select, DetailSelect):
            event.select.sync_current_style(value)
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

    def _reset_scroll(self) -> None:
        self.query_one("#details-scroll", VerticalScroll).scroll_home(animate=False)

# GitHub diff color scheme (dark mode)
DIFF_ADDED_BG = "#e2f0cb"
DIFF_REMOVED_BG = "#f2e8e8"
DIFF_CHANGED_BG = "#e1e4e8"
DIFF_CURSOR_BG = "#c5c5c5"

# GitHub diff color scheme (light mode)
DIFF_ADDED_BG_LIGHT = "#e6f7d8"
DIFF_REMOVED_BG_LIGHT = "#ffdad5"
DIFF_CHANGED_BG_LIGHT = "#fff1e0"
DIFF_CURSOR_BG_LIGHT = "#eaeef2"
EXCLUDED_STATUS_CHOICES = frozenset({"blocked", "done"})

def status_choice_allowed(state: str) -> bool:
    normalized = state.strip()
    return bool(normalized) and normalized.lower() not in EXCLUDED_STATUS_CHOICES
