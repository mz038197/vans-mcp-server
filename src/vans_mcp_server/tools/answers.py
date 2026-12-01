"""The answer shapes that the cloud tools and the Local Tools share."""

from __future__ import annotations

import json
from typing import Any


def to_json(payload: dict[str, Any]) -> str:
    """The tool answer as JSON text; Chinese stays readable."""
    return json.dumps(payload, ensure_ascii=False)


def refusal(code: str, message: str) -> dict[str, str]:
    """A refusal that the agent passes on: ``message`` is for the student."""
    return {"error": code, "message": message}
