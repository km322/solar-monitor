"""What ``service`` and its three backends share: how a backend describes the installed service."""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import PROJECT_ROOT

LOGS = PROJECT_ROOT / "logs"
LAST_EXIT = LOGS / "last-exit"


@dataclass
class State:
    """The installed service: the manager's ``facts``, the Python it runs and ``hints`` on what to fix."""

    running: bool
    facts: list[str]
    python: str | None
    hints: list[str] = field(default_factory=list)
