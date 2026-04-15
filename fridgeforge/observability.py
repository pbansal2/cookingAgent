from __future__ import annotations

from contextlib import contextmanager
from typing import Any


try:
    from langfuse import get_client
except ImportError:  # pragma: no cover - optional dependency during local code review
    get_client = None


@contextmanager
def observe(
    *,
    name: str,
    as_type: str = "span",
    input_payload: Any | None = None,
    metadata: dict[str, Any] | None = None,
    session_id: str | None = None,
):
    """Best-effort Langfuse observation wrapper."""

    if get_client is None:
        yield None
        return

    try:
        client = get_client()
    except Exception:
        yield None
        return

    with client.start_as_current_observation(
        as_type=as_type,
        name=name,
        input=input_payload,
    ) as observation:
        update_payload: dict[str, Any] = {}
        if metadata:
            update_payload["metadata"] = metadata
        if session_id:
            update_payload["session_id"] = session_id
        if update_payload:
            observation.update(**update_payload)

        try:
            yield observation
        except Exception as exc:
            try:
                observation.update(output={"error": str(exc)})
            except Exception:
                pass
            raise


def flush_langfuse() -> None:
    """Flush the Langfuse client in short-lived request handlers."""

    if get_client is None:
        return

    try:
        get_client().flush()
    except Exception:
        return
