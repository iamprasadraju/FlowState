from __future__ import annotations

import math
import time
from dataclasses import dataclass

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Static

PRESET_MINUTES = (5, 15, 25, 45)
DEFAULT_MINUTES = 25
MIN_SECONDS = 60
MAX_SECONDS = 180 * 60
TICK_INTERVAL = 0.05
ROLL_DURATION = 0.28
ROLL_FRAME_INTERVAL = 0.025
ROLL_STEPS = 6

FLAP_TOP_BG = "#1f1f1f"
FLAP_BOTTOM_BG = "#151515"
DIGIT_COLOR = "#f5f5f5"
ACCENT_COLOR = "#ff9f1c"
RUNNING_COLOR = "#4ebf71"
HINGE_COLOR = "#5a5a5a"
DIM_COLOR = "#808080"
PROGRESS_TRACK_COLOR = "#2a2a2a"
PARTIAL_BLOCKS = ("", "▏", "▎", "▍", "▌", "▋", "▊", "▉")

DIGIT_GLYPHS: dict[str, tuple[str, ...]] = {
    "0": (
        "█████",
        "█   █",
        "█   █",
        "█   █",
        "█████",
    ),
    "1": (
        "  ██ ",
        " ███ ",
        "  ██ ",
        "  ██ ",
        " ████",
    ),
    "2": (
        "█████",
        "    █",
        "█████",
        "█    ",
        "█████",
    ),
    "3": (
        "█████",
        "    █",
        " ████",
        "    █",
        "█████",
    ),
    "4": (
        "█   █",
        "█   █",
        "█████",
        "    █",
        "    █",
    ),
    "5": (
        "█████",
        "█    ",
        "█████",
        "    █",
        "█████",
    ),
    "6": (
        "█████",
        "█    ",
        "█████",
        "█   █",
        "█████",
    ),
    "7": (
        "█████",
        "    █",
        "   █ ",
        "  █  ",
        "  █  ",
    ),
    "8": (
        "█████",
        "█   █",
        "█████",
        "█   █",
        "█████",
    ),
    "9": (
        "█████",
        "█   █",
        "█████",
        "    █",
        "█████",
    ),
}


def format_duration(total_seconds: int, *, force_hours: bool = False) -> str:
    seconds = max(0, total_seconds)
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0 or force_hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


class FlipClockState:
    def __init__(self, default_minutes: int = DEFAULT_MINUTES) -> None:
        self.mode: str = "countdown"
        self.duration_seconds: int = self._clamp_duration(default_minutes * 60)
        self.running: bool = False
        self.finished: bool = False
        self._remaining: float = float(self.duration_seconds)
        self._elapsed: float = 0.0
        self._anchor: float | None = None
        self._notified_finished: bool = False

    def _sync(self, now: float | None = None) -> None:
        if not self.running or self._anchor is None:
            return
        current = time.monotonic() if now is None else now
        delta = max(0.0, current - self._anchor)
        self._anchor = current
        if self.mode == "countdown":
            self._remaining = max(0.0, self._remaining - delta)
            if self._remaining <= 0.0:
                self.running = False
                self.finished = True
                self._anchor = None
        else:
            self._elapsed += delta

    def toggle(self, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        self._sync(current)
        if self.running:
            self.running = False
            self._anchor = None
            return
        if self.mode == "countdown" and self._remaining <= 0.0:
            self._remaining = float(self.duration_seconds)
            self.finished = False
            self._notified_finished = False
        self.running = True
        self._anchor = current

    def reset(self) -> None:
        self.running = False
        self.finished = False
        self._anchor = None
        self._remaining = float(self.duration_seconds)
        self._elapsed = 0.0
        self._notified_finished = False

    def toggle_mode(self) -> None:
        self.mode = "stopwatch" if self.mode == "countdown" else "countdown"
        self.reset()

    def set_preset(self, minutes: int) -> None:
        self.mode = "countdown"
        self.duration_seconds = self._clamp_duration(minutes * 60)
        self.reset()

    def adjust_minutes(self, delta_minutes: int) -> None:
        if self.mode != "countdown":
            self.mode = "countdown"
        target = self._clamp_duration(self.duration_seconds + delta_minutes * 60)
        if target == self.duration_seconds:
            return
        self.duration_seconds = target
        if not self.running:
            self._remaining = float(target)
            self.finished = False
            self._notified_finished = False

    def remaining_seconds(self, now: float | None = None) -> float:
        self._sync(now)
        return self._remaining

    def elapsed_seconds(self, now: float | None = None) -> float:
        self._sync(now)
        return self._elapsed

    def display_seconds(self, now: float | None = None) -> int:
        self._sync(now)
        if self.mode == "countdown":
            if self._remaining <= 0.0:
                return 0
            return math.ceil(self._remaining)
        return int(self._elapsed)

    def progress(self, now: float | None = None) -> float:
        self._sync(now)
        if self.mode != "countdown" or self.duration_seconds <= 0:
            return 0.0
        done = self.duration_seconds - self._remaining
        return max(0.0, min(1.0, done / self.duration_seconds))

    def status_label(self, now: float | None = None) -> str:
        self._sync(now)
        if self.running:
            return "RUNNING"
        if self.finished:
            return "TIME'S UP"
        if self.mode == "countdown" and self._remaining < self.duration_seconds:
            return "PAUSED"
        if self.mode == "stopwatch" and self._elapsed > 0.0:
            return "PAUSED"
        return "READY"

    def consume_finished_notice(self, now: float | None = None) -> bool:
        self._sync(now)
        if self.mode == "countdown" and self.finished and not self._notified_finished:
            self._notified_finished = True
            return True
        return False

    @staticmethod
    def _clamp_duration(seconds: int) -> int:
        return max(MIN_SECONDS, min(MAX_SECONDS, seconds))


def _lerp_hex(start: str, end: str, t: float) -> str:
    clamped = max(0.0, min(1.0, t))
    sr, sg, sb = int(start[1:3], 16), int(start[3:5], 16), int(start[5:7], 16)
    er, eg, eb = int(end[1:3], 16), int(end[3:5], 16), int(end[5:7], 16)
    r = round(sr + (er - sr) * clamped)
    g = round(sg + (eg - sg) * clamped)
    b = round(sb + (eb - sb) * clamped)
    return f"#{r:02x}{g:02x}{b:02x}"


@dataclass(slots=True)
class _DigitRoll:
    previous: str
    target: str
    direction: int  # 1 = roll down (countdown), -1 = roll up (stopwatch)
    started: float


def _ease_out_quad(t: float) -> float:
    clamped = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - clamped) ** 2


def render_flip_card(
    digit: str,
    *,
    roll: _DigitRoll | None = None,
    progress: float = 1.0,
    finished: bool = False,
) -> Text:
    target_fg = ACCENT_COLOR if finished else DIGIT_COLOR
    new_glyph = DIGIT_GLYPHS[digit]

    if roll is None:
        visible_rows = [(row, target_fg) for row in new_glyph]
        hinge = HINGE_COLOR
    else:
        eased = _ease_out_quad(progress)
        step = max(1, min(ROLL_STEPS - 1, int(eased * (ROLL_STEPS - 1)) + 1))
        old_glyph = DIGIT_GLYPHS[roll.previous]
        old_fg = _lerp_hex(target_fg, HINGE_COLOR, eased)
        new_fg = _lerp_hex(ACCENT_COLOR, target_fg, eased)
        hinge = _lerp_hex(ACCENT_COLOR, HINGE_COLOR, eased)
        blank = ("     ", target_fg)

        if roll.direction >= 0:
            # Roll down: new enters from top, old exits bottom
            strip = [
                *((row, new_fg) for row in new_glyph),
                blank,
                *((row, old_fg) for row in old_glyph),
            ]
            start = ROLL_STEPS - step
        else:
            # Roll up: old exits top, new enters from bottom
            strip = [
                *((row, old_fg) for row in old_glyph),
                blank,
                *((row, new_fg) for row in new_glyph),
            ]
            start = step
        visible_rows = strip[start : start + 5]

    text = Text()
    for idx, (content, fg) in enumerate(visible_rows):
        bg = FLAP_TOP_BG if idx <= 2 else FLAP_BOTTOM_BG
        style = f"{fg} bold on {bg}"
        if idx == 2:
            text.append("─", style=f"{hinge} on {bg}")
            text.append(content, style=style)
            text.append("─", style=f"{hinge} on {bg}")
        else:
            text.append(f" {content} ", style=style)
        if idx < 4:
            text.append("\n")
    return text


def render_colon(*, color: str) -> Text:
    text = Text()
    lines = (
        "   ",
        " █ ",
        "   ",
        " █ ",
        "   ",
    )
    for idx, line in enumerate(lines):
        text.append(line, style=f"{color} bold")
        if idx < 4:
            text.append("\n")
    return text


class FlipClockOverlay(ModalScreen[None]):
    HINT_TEXT = "Space Start/Pause · r Reset · m Mode · 1-4 Presets · -/+ Min"
    CLOSE_LABEL = "Esc/c/q Close"

    BINDINGS = [
        ("escape", "close", "Close"),
        ("c", "close", "Close"),
        ("q", "close", "Close"),
        ("space", "toggle", "Start/Pause"),
        ("r", "reset", "Reset"),
        ("m", "toggle_mode", "Mode"),
        ("1", "preset_1", "5m"),
        ("2", "preset_2", "15m"),
        ("3", "preset_3", "25m"),
        ("4", "preset_4", "45m"),
        ("-", "sub_minute", "-1m"),
        ("minus", "sub_minute", "-1m"),
        ("=", "add_minute", "+1m"),
        ("+", "add_minute", "+1m"),
        ("plus", "add_minute", "+1m"),
    ]

    def __init__(self, state: FlipClockState) -> None:
        super().__init__(id="clock-overlay")
        self.state = state
        self._tick_timer: Timer | None = None
        self._roll_timer: Timer | None = None
        self._last_formatted = format_duration(state.display_seconds())
        self._rolls: dict[int, _DigitRoll] = {}

    def compose(self) -> ComposeResult:
        with Vertical(id="clock-window"):
            yield Static(
                "",
                id="clock-meta",
                classes="clock-meta",
                markup=False,
            )
            with Horizontal(id="clock-cards"):
                for slot in range(6):
                    yield Static(
                        "",
                        id=f"clock-digit-{slot}",
                        classes="flip-card",
                        markup=False,
                    )
                    if slot in (1, 3):
                        yield Static(
                            "",
                            id=f"clock-colon-{slot}",
                            classes="flip-colon",
                            markup=False,
                        )
            yield Static(
                "",
                id="clock-compact",
                classes="clock-compact",
                markup=False,
            )
            yield Static(
                "",
                id="clock-progress",
                classes="clock-progress",
                markup=False,
            )
            with Horizontal(id="clock-actions"):
                yield Static(
                    self.HINT_TEXT,
                    id="clock-hint",
                    classes="clock-hint",
                    markup=False,
                )

    def on_mount(self) -> None:
        window = self.query_one("#clock-window", Vertical)
        window.border_title = "Flip Clock"
        window.border_subtitle = self.CLOSE_LABEL
        self._last_formatted = format_duration(self.state.display_seconds())
        self._render_all(animate=False)
        self._tick_timer = self.set_interval(TICK_INTERVAL, self._on_tick)

    def on_resize(self) -> None:
        self._render_all(animate=False)

    def on_unmount(self) -> None:
        if self._tick_timer is not None:
            self._tick_timer.stop()
            self._tick_timer = None
        if self._roll_timer is not None:
            self._roll_timer.stop()
            self._roll_timer = None

    def action_close(self) -> None:
        self.dismiss()

    def action_toggle(self) -> None:
        self.state.toggle()
        self._render_all(animate=True)

    def action_reset(self) -> None:
        self.state.reset()
        self._clear_rolls()
        self._last_formatted = format_duration(self.state.display_seconds())
        self._render_all(animate=False)

    def action_toggle_mode(self) -> None:
        self.state.toggle_mode()
        self._clear_rolls()
        self._last_formatted = format_duration(self.state.display_seconds())
        self._render_all(animate=False)

    def action_preset_1(self) -> None:
        self._apply_preset(PRESET_MINUTES[0])

    def action_preset_2(self) -> None:
        self._apply_preset(PRESET_MINUTES[1])

    def action_preset_3(self) -> None:
        self._apply_preset(PRESET_MINUTES[2])

    def action_preset_4(self) -> None:
        self._apply_preset(PRESET_MINUTES[3])

    def action_sub_minute(self) -> None:
        self.state.adjust_minutes(-1)
        self._render_all(animate=False)

    def action_add_minute(self) -> None:
        self.state.adjust_minutes(1)
        self._render_all(animate=False)

    def _apply_preset(self, minutes: int) -> None:
        self.state.set_preset(minutes)
        self._clear_rolls()
        self._last_formatted = format_duration(self.state.display_seconds())
        self._render_all(animate=False)

    def _clear_rolls(self) -> None:
        self._rolls.clear()
        if self._roll_timer is not None:
            self._roll_timer.stop()
            self._roll_timer = None

    def _on_tick(self) -> None:
        if self.state.consume_finished_notice():
            self.app.bell()
        self._render_all(animate=True)

    def _advance_rolls(self) -> None:
        now = time.monotonic()
        expired = [
            slot
            for slot, roll in self._rolls.items()
            if (now - roll.started) >= ROLL_DURATION
        ]
        for slot in expired:
            del self._rolls[slot]
        if not self._rolls and self._roll_timer is not None:
            self._roll_timer.stop()
            self._roll_timer = None
        self._render_cards(self._last_formatted, now=now)

    def _render_all(self, *, animate: bool) -> None:
        now = time.monotonic()
        display_seconds = self.state.display_seconds(now)
        formatted = format_duration(display_seconds)
        if formatted != self._last_formatted:
            if animate and len(formatted) == len(self._last_formatted):
                old_digits = self._last_formatted.replace(":", "")
                new_digits = formatted.replace(":", "")
                offset = 6 - len(new_digits)
                direction = 1 if self.state.mode == "countdown" else -1
                for idx, (old_ch, new_ch) in enumerate(zip(old_digits, new_digits)):
                    if old_ch != new_ch:
                        self._rolls[offset + idx] = _DigitRoll(
                            previous=old_ch,
                            target=new_ch,
                            direction=direction,
                            started=now,
                        )
                if self._rolls and self._roll_timer is None:
                    self._roll_timer = self.set_interval(
                        ROLL_FRAME_INTERVAL,
                        self._advance_rolls,
                    )
            else:
                self._clear_rolls()
            self._last_formatted = formatted

        self._render_meta(now)
        self._render_cards(formatted, now=now)
        self._render_progress(now)

    def _render_meta(self, now: float) -> None:
        mode_text = "COUNTDOWN" if self.state.mode == "countdown" else "STOPWATCH"
        status = self.state.status_label(now)
        if status == "RUNNING":
            status_style = f"{RUNNING_COLOR} bold"
        elif status in ("PAUSED", "TIME'S UP"):
            status_style = f"{ACCENT_COLOR} bold"
        else:
            status_style = DIM_COLOR
        meta = Text.assemble(
            (mode_text, "bold"),
            (" · ", HINGE_COLOR),
            (status, status_style),
        )
        if self.state.mode == "countdown":
            meta.append(" · ", style=HINGE_COLOR)
            meta.append(
                format_duration(self.state.duration_seconds),
                style=DIM_COLOR,
            )
        self.query_one("#clock-meta", Static).update(meta)

    def _render_cards(self, formatted: str, *, now: float | None = None) -> None:
        digits = formatted.replace(":", "")
        show_hours = len(digits) == 6
        required_width = 72 if show_hours else 48
        terminal_width = self.size.width or 80
        use_compact = terminal_width < required_width

        cards = self.query_one("#clock-cards", Horizontal)
        compact = self.query_one("#clock-compact", Static)
        if use_compact:
            cards.display = False
            compact.display = True
            style = f"{ACCENT_COLOR} bold" if self.state.finished else "bold"
            compact.update(Text(formatted, style=style))
            return

        cards.display = True
        compact.display = False
        current = time.monotonic() if now is None else now
        if self.state.running:
            breath = 0.5 + 0.5 * math.cos(current * 2.0 * math.pi)
            colon_color = _lerp_hex(HINGE_COLOR, ACCENT_COLOR, breath)
        else:
            colon_color = ACCENT_COLOR

        for slot in range(6):
            widget = self.query_one(f"#clock-digit-{slot}", Static)
            if slot < 2 and not show_hours:
                widget.display = False
                continue
            widget.display = True
            digit_index = slot if show_hours else slot - 2
            ch = digits[digit_index]
            roll = self._rolls.get(slot)
            progress = (
                1.0
                if roll is None
                else min(1.0, (current - roll.started) / ROLL_DURATION)
            )
            widget.update(
                render_flip_card(
                    ch,
                    roll=roll,
                    progress=progress,
                    finished=self.state.finished,
                )
            )

        self.query_one("#clock-colon-1", Static).display = show_hours
        if show_hours:
            self.query_one("#clock-colon-1", Static).update(
                render_colon(color=colon_color)
            )
        self.query_one("#clock-colon-3", Static).update(
            render_colon(color=colon_color)
        )

    def _render_progress(self, now: float) -> None:
        bar = self.query_one("#clock-progress", Static)
        if self.state.mode != "countdown":
            bar.update("")
            return
        available = max(16, (self.size.width or 66) - 10)
        bar_width = min(56, available)
        ratio = self.state.progress(now)
        exact = ratio * bar_width
        full = int(exact)
        eighth = int(round((exact - full) * 8))
        if eighth == 8:
            full += 1
            eighth = 0
        text = Text()
        if full > 0:
            text.append("█" * min(full, bar_width), style=f"{ACCENT_COLOR} on {PROGRESS_TRACK_COLOR}")
        if eighth > 0 and full < bar_width:
            text.append(PARTIAL_BLOCKS[eighth], style=f"{ACCENT_COLOR} on {PROGRESS_TRACK_COLOR}")
        used = min(bar_width, full + (1 if eighth > 0 else 0))
        if used < bar_width:
            text.append(" " * (bar_width - used), style=f"on {PROGRESS_TRACK_COLOR}")
        bar.update(text)
