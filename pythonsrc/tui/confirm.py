from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static


class ConfirmDialog(ModalScreen[bool]):
    BINDINGS = [
        ("escape", "cancel", "No"),
        ("n", "cancel", "No"),
        ("y", "confirm", "Yes"),
    ]

    def __init__(
        self,
        title: str,
        message: str,
        *,
        confirm_label: str = "Yes",
        cancel_label: str = "No",
    ) -> None:
        super().__init__(id="confirm-dialog")
        self.heading = title
        self.message = message
        self.confirm_label = confirm_label
        self.cancel_label = cancel_label

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-window"):
            yield Static(
                self.heading,
                id="confirm-title",
                classes="confirm-title",
                markup=False,
            )
            yield Static(
                self.message,
                id="confirm-message",
                classes="confirm-message",
                markup=False,
            )
            with Horizontal(id="confirm-actions"):
                yield Button(
                    self.cancel_label,
                    id="confirm-cancel",
                    classes="confirm-action",
                    compact=True,
                )
                yield Button(
                    self.confirm_label,
                    id="confirm-ok",
                    classes="confirm-action",
                    variant="primary",
                    compact=True,
                )

    def on_mount(self) -> None:
        self.query_one("#confirm-cancel", Button).focus()

    def action_confirm(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#confirm-ok")
    def _on_confirm_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(True)

    @on(Button.Pressed, "#confirm-cancel")
    def _on_cancel_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(False)
