"""Language models used by Change Radar receive structured facts and no tools."""

from __future__ import annotations

from typing import Protocol


class LanguageModel(Protocol):
    provider: str
    model_name: str

    def brief(self, facts: dict[str, object]) -> str:
        """Return a JSON briefing. Implementations must not call tools."""
