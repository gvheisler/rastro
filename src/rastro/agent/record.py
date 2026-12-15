"""Where answers go after they are given: the metrics and, with consent, the texts.

The agent calls a Recorder once per answer. Recording is best effort: a recorder that fails
is logged and ignored, so a broken log never breaks the chat.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from rastro.config import Settings

if TYPE_CHECKING:
    from rastro.agent.run import Answer

log = logging.getLogger(__name__)
Source = Literal["ui", "cli", "bench"]


@dataclass(frozen=True)
class AskContext:
    """Who asked, from where, and whether the texts may be kept."""

    source: Source = "cli"
    username: str | None = None
    role: str | None = None
    session_id: str | None = None
    # Without consent only numbers are kept: no question, answer or SQL text.
    consent: bool = True
    run_tag: str | None = None


DEFAULT_CONTEXT = AskContext()


class Recorder(Protocol):
    def record(self, answer: Answer, context: AskContext) -> int | None:
        """Store one answer; return its id when the store gives one."""
        ...


class NullRecorder:
    def record(self, answer: Answer, context: AskContext) -> int | None:
        return None


class JsonlRecorder:
    """One JSON line per answer in a local file, for runs on the author's machine."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def record(self, answer: Answer, context: AskContext) -> int | None:
        from rastro.store.recorder import stored_error

        keep = context.consent
        record = {
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "source": context.source,
            "username": context.username,
            "run_tag": context.run_tag,
            "question": answer.question if keep else None,
            "status": answer.status,
            "sql": answer.sql if keep else None,
            "rows": len(answer.rows),
            "model": answer.model,
            "model_id": answer.model_id,
            "provider": answer.provider,
            "latency_s": answer.latency_s,
            "steps": answer.steps,
            "guard_blocks": answer.guard_blocks,
            "filter_blocks": answer.filter_blocks,
            "unrequested_filters": list(answer.unrequested_filters) if keep else None,
            "assumptions": list(answer.assumptions) if keep else None,
            "sql_errors": answer.sql_errors,
            "input_tokens": answer.input_tokens,
            "output_tokens": answer.output_tokens,
            "cached_input_tokens": answer.cached_input_tokens,
            "cost_usd": answer.cost_usd,
            "error": stored_error(answer.error, keep),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return None


class MultiRecorder:
    """Several recorders; the id comes from the first one that gives one."""

    def __init__(self, recorders: Sequence[Recorder]) -> None:
        self.recorders = list(recorders)

    def record(self, answer: Answer, context: AskContext) -> int | None:
        record_id = None
        for recorder in self.recorders:
            try:
                result = recorder.record(answer, context)
            except Exception:
                log.warning("recorder %s failed", type(recorder).__name__, exc_info=True)
                continue
            record_id = record_id if record_id is not None else result
        return record_id


def build_recorder(settings: Settings) -> Recorder:
    """The database recorder when the app role is configured, plus the JSONL file if on."""
    recorders: list[Recorder] = []
    if settings.app_dsn:
        from rastro.store.recorder import PostgresRecorder

        recorders.append(PostgresRecorder(settings.app_dsn))
    if settings.rastro_jsonl_log:
        recorders.append(JsonlRecorder(settings.rastro_log_dir / "agent.jsonl"))
    return MultiRecorder(recorders)
