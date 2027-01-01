from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Protocol, runtime_checkable


class FlowBackendError(Exception):
    """Error raised by a Flow backend when a backend operation fails."""


@dataclass(frozen=True, slots=True)
class ProjectConfig:
    project: str
    author: str
    repo_url: str


@dataclass(frozen=True, slots=True)
class IssueSummary:
    """Issue data shown in the list and detail header.

    `id` must be stable and unique within a snapshot.
    """

    id: str
    title: str
    state: str = ""
    priority: str = ""
    type: str = ""
    link: str = ""
    tags: tuple[str, ...] = ()
    date: date | None = None
    updated: date | None = None
    due: date | None = None


@dataclass(frozen=True, slots=True)
class IssueDetail:
    """Issue metadata and its Markdown body without YAML frontmatter."""

    summary: IssueSummary
    markdown: str


@dataclass(frozen=True, slots=True)
class ProjectSnapshot:
    """Project config and issues in the order they should appear in the list."""

    config: ProjectConfig
    issues: tuple[IssueSummary, ...]


@runtime_checkable
class FlowBackend(Protocol):
    """Data and external-action boundary implemented by the Flow backend."""

    def load_project(self) -> ProjectSnapshot:
        """Return the project config and the current issue summaries."""
        ...

    def load_issue(self, issue_id: str) -> IssueDetail:
        """Return an issue's metadata and Markdown body without frontmatter."""
        ...

    def open_issue(self, issue_id: str) -> None:
        """Open an issue's Markdown in an external viewer."""
        ...

    def edit_issue(self, issue_id: str) -> None:
        """Open an issue's Markdown in an external editor and wait for it."""
        ...

    def update_issue(
        self,
        issue_id: str,
        changes: Mapping[str, str | date | None],
    ) -> IssueSummary:
        """Update editable metadata (`state`, `priority`, `type`, `due`) and return it."""
        ...
