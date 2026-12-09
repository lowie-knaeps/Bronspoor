import asyncio
import logging
from uuid import uuid4

import httpx

from .config import Settings
from .context import (
    ContextConflict,
    ContextSegment,
    context_columns,
    context_segments,
    find_existing_claim,
    validate_context,
)
from .db import Database
from .models import AnalysisProvider, Suggestion
from .suggestions import suggest

logger = logging.getLogger(__name__)


class AnalysisQueue:
    """One analysis at a time in the app's single backend process."""

    def __init__(self, db: Database, settings: Settings, model_lock: asyncio.Lock | None = None):
        self.db = db
        self.settings = settings
        self.provider: AnalysisProvider = "ollama" if settings.ollama_model else "heuristic"
        self._lock = model_lock if model_lock is not None else asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    def schedule(self, recording_id: str) -> None:
        task = asyncio.create_task(self.run(recording_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def fail(self, recording_id: str, message: str) -> None:
        self.db.execute(
            "UPDATE recordings SET analysis_status='failed', analysis_error=? "
            "WHERE id=? AND analysis_status IN ('queued','running')",
            (message, recording_id),
        )

    async def run(self, recording_id: str) -> None:
        try:
            async with self._lock:
                with self.db.connect() as conn:
                    started = conn.execute(
                        "UPDATE recordings SET analysis_status='running' "
                        "WHERE id=? AND status='ready' AND analysis_status='queued'",
                        (recording_id,),
                    ).rowcount
                    if not started:
                        return
                    segments = context_segments(conn, recording_id)
                provider, proposals = await suggest(self.settings, segments)
                self.store(recording_id, segments, provider, proposals)
        except asyncio.CancelledError:
            self.fail(recording_id, "De analyse is onderbroken doordat de server stopte. Probeer opnieuw.")
            raise
        except ContextConflict as exc:
            self.fail(recording_id, str(exc))
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            logger.warning("Suggestion provider failed (%s)", type(exc).__name__)
            self.fail(recording_id, "Claimsuggesties niet beschikbaar. Probeer opnieuw of markeer zelf.")
        except Exception:
            logger.exception("Unexpected analysis error for %s", recording_id)
            self.fail(recording_id, "De analyse kon niet worden opgeslagen. Probeer opnieuw.")

    def store(
        self, recording_id: str, segments: list[ContextSegment], provider: str, proposals: list[Suggestion]
    ) -> None:
        with self.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            recording = conn.execute(
                "SELECT analysis_status FROM recordings WHERE id=?", (recording_id,)
            ).fetchone()
            if recording is None or recording["analysis_status"] != "running":
                return
            current = context_segments(conn, recording_id)
            if current != segments:
                conn.execute(
                    "UPDATE recordings SET analysis_status='failed', analysis_error=? WHERE id=?",
                    ("Het transcript is ondertussen gewijzigd. Probeer de analyse opnieuw.", recording_id),
                )
                return
            for proposal in proposals:
                spans = validate_context(current, proposal.spans)
                if find_existing_claim(conn, spans):
                    continue
                segment_id, start, end, quote, snapshot = context_columns(spans)
                conn.execute(
                    """INSERT INTO claims
                       (id,recording_id,segment_id,start_char,end_char,quote,context_spans,text,reason,query,origin,claim_type)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        str(uuid4()),
                        recording_id,
                        segment_id,
                        start,
                        end,
                        quote,
                        snapshot,
                        proposal.statement or quote,
                        proposal.reason,
                        proposal.query,
                        provider,
                        proposal.claim_type,
                    ),
                )
            conn.execute(
                "UPDATE recordings SET analysis_status='completed', analysis_provider=?, analysis_error=NULL "
                "WHERE id=?",
                (provider, recording_id),
            )
