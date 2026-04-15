from __future__ import annotations

import json
from pathlib import Path
from typing import Any


STATE_DIR = Path(".fridgeforge_state")


def _state_path(session_id: str) -> Path:
    safe_session_id = "".join(character for character in session_id if character.isalnum() or character in {"-", "_"})
    if not safe_session_id:
        safe_session_id = "default"
    return STATE_DIR / f"{safe_session_id}.json"


def load_state(session_id: str) -> dict[str, Any]:
    """Load persisted app state for one browser session."""

    path = _state_path(session_id)
    if not path.exists():
        return {}

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(session_id: str, state: dict[str, Any]) -> None:
    """Persist app state to a local JSON file."""

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = _state_path(session_id)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")

