"""Deterministic briefing model.

It reads counts and allowlisted ids only. Instruction text inside source
records never reaches this function, and it would be ignored if it did:
the stub does not parse free-form prose.
"""

from __future__ import annotations

import json
from typing import Any

from engineering_pulse.llm.facts import deterministic_summary


class StubModel:
    provider = "stub"
    model_name = "deterministic-stub"

    def __init__(self) -> None:
        self.prompts: list[dict[str, Any]] = []

    def brief(self, facts: dict[str, Any]) -> str:
        self.prompts.append(facts)
        payload = {
            "summary": deterministic_summary(facts),
            "highlights": [
                f"{link['revision']} references {link['jira_key']}" for link in facts["jira_links"]
            ],
            "cited_ids": list(facts["allowed_ids"]),
        }
        return json.dumps(payload)
