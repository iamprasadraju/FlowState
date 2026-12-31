from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal

from .widgets import IssueDetailsPane, IssueTablePane


class Workspace(Horizontal):
    def compose(self) -> ComposeResult:
        yield IssueTablePane()
        yield IssueDetailsPane()
