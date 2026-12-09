import asyncio
import json
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from .analysis import AnalysisQueue
from .config import Settings
from .context import (
    ContextConflict,
    ContextSegment,
    claim_spans,
    context_columns,
    context_is_stale,
    context_segments,
    find_existing_claim,
    validate_context,
)
from .db import Database, reserve_analysis
from .models import (
    ClaimContentEdit,
    ClaimContext,
    ClaimEdit,
    ClaimNarrativeEdit,
    ClaimRecord,
    ClaimSpan,
    ClaimStatusEdit,
    HealthView,
    RecordingSummary,
    RecordingView,
    SearchRequest,
    SearchResponse,
    SegmentEdit,
    SegmentView,
    SourceEdit,
    SourceView,
)
from .research import (
    ResearchRequest,
    ResearchRun,
    ResearchService,
    claim_snapshot,
    local_ollama,
    stored_research,
)
from .search import search_sources
from .transcription import Transcriber, WhisperTranscriber, process_recording

logger = logging.getLogger(__name__)
AUDIO_TYPES = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".ogg": "audio/ogg",
    ".webm": "audio/webm",
    ".flac": "audio/flac",
}


def checked_context(segments: list[ContextSegment], requested: list[ClaimSpan]) -> list[ClaimSpan]:
    try:
        return validate_context(segments, requested)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def existing_claim(conn: sqlite3.Connection, spans: list[ClaimSpan]) -> str | None:
    try:
        return find_existing_claim(conn, spans)
    except ContextConflict as exc:
        raise HTTPException(409, str(exc)) from exc


def create_app(settings: Settings | None = None, transcriber: Transcriber | None = None) -> FastAPI:
    settings = settings or Settings()
    db = Database(settings.data_dir / "bronspoor.sqlite3")
    engine = transcriber or WhisperTranscriber(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.initialize()
        (settings.data_dir / "audio").mkdir(exist_ok=True)
        app.state.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper")
        app.state.jobs = set()
        app.state.uploads_in_progress = 0
        model_lock = asyncio.Lock()
        app.state.analysis = AnalysisQueue(db, settings, model_lock)
        app.state.research = ResearchService(db, settings, model_lock)
        app.state.research.recover()
        try:
            yield
        finally:
            jobs = list(app.state.jobs)
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            await app.state.research.close()
            await app.state.analysis.close()
            await asyncio.to_thread(app.state.worker.shutdown, wait=True, cancel_futures=True)

    app = FastAPI(title="Bronspoor", version="0.1.0", lifespan=lifespan)
    app.state.db = db
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
    )

    @app.exception_handler(sqlite3.Error)
    async def database_error(request: Request, exc: sqlite3.Error):
        logger.exception("Database error", exc_info=exc)
        return JSONResponse(
            status_code=503, content={"detail": "Opslaan is tijdelijk niet mogelijk. Probeer opnieuw."}
        )

    def require(table: str, object_id: str) -> dict:
        # table is an internal constant, never request input.
        row = db.one(f"SELECT * FROM {table} WHERE id=?", (object_id,))
        if row is None:
            raise HTTPException(404, "Niet gevonden.")
        return row

    def detail(recording_id: str, include_research: bool = False) -> dict:
        with db.connect() as conn:
            conn.execute("BEGIN")
            recording = conn.execute("SELECT * FROM recordings WHERE id=?", (recording_id,)).fetchone()
            if recording is None:
                raise HTTPException(404, "Niet gevonden.")
            row = dict(recording)
            row.pop("file_path")
            row["segments"] = [
                dict(segment)
                for segment in conn.execute(
                    "SELECT * FROM segments WHERE recording_id=? ORDER BY start, rowid", (recording_id,)
                )
            ]
            segments: list[ContextSegment] = [
                {"id": segment["id"], "text": segment["text"]} for segment in row["segments"]
            ]
            claims = []
            for stored_claim in conn.execute(
                "SELECT * FROM claims WHERE recording_id=? ORDER BY rowid", (recording_id,)
            ):
                claim = dict(stored_claim)
                spans = claim_spans(stored_claim)
                claim.pop("context_spans")
                claim["spans"] = [span.model_dump() for span in spans]
                claim["anchor_stale"] = context_is_stale(segments, spans)
                claim["sources"] = [
                    dict(source)
                    for source in conn.execute(
                        "SELECT * FROM sources WHERE claim_id=? ORDER BY rowid", (claim["id"],)
                    )
                ]
                if include_research:
                    snapshot = claim_snapshot(conn, claim["id"])
                    if snapshot is not None:
                        run = stored_research(conn, claim["id"], snapshot[1])
                        if run:
                            claim["research"] = run.model_dump(mode="json")
                claims.append(claim)
            row["claims"] = claims
            return row

    @app.get("/api/health", response_model=HealthView)
    def health():
        return {
            "status": "ok",
            "suggestion_provider": "ollama" if settings.ollama_model else "heuristic",
            "ollama_model": settings.ollama_model or None,
            "whisper_model": settings.whisper_model,
            "web_search_enabled": bool(settings.web_search_url),
            "research_active": app.state.research.busy,
        }

    @app.get("/api/recordings", response_model=list[RecordingSummary])
    def recordings():
        return db.all(
            "SELECT id,name,status,error,language,duration,created_at FROM recordings ORDER BY created_at DESC"
        )

    @app.post("/api/recordings", status_code=202, response_model=RecordingView)
    async def upload(file: UploadFile):
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in AUDIO_TYPES:
            await file.close()
            raise HTTPException(415, "Kies WAV, MP3, M4A, MP4, OGG, WebM of FLAC.")
        if len(app.state.jobs) + app.state.uploads_in_progress >= 3:
            await file.close()
            raise HTTPException(429, "Er staan al drie transcripties in de wachtrij. Wacht even.")
        recording_id = str(uuid4())
        path = settings.data_dir / "audio" / f"{recording_id}{suffix}"
        size = 0
        app.state.uploads_in_progress += 1
        try:
            with path.open("wb") as out:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > settings.max_upload_bytes:
                        raise HTTPException(413, "Het bestand is groter dan 100 MB.")
                    out.write(chunk)
            if size == 0:
                raise HTTPException(422, "Het audiobestand is leeg.")
            db.execute(
                "INSERT INTO recordings (id,name,file_path,status) VALUES (?,?,?,'queued')",
                (recording_id, (file.filename or "Opname")[:250], str(path)),
            )
        except Exception:
            path.unlink(missing_ok=True)
            raise
        finally:
            await file.close()
            app.state.uploads_in_progress -= 1

        async def finish_upload() -> None:
            reserved = await asyncio.get_running_loop().run_in_executor(
                app.state.worker,
                process_recording,
                db,
                engine,
                recording_id,
                path,
                app.state.analysis.provider,
            )
            if reserved:
                app.state.analysis.schedule(recording_id)

        task = asyncio.create_task(finish_upload())
        app.state.jobs.add(task)
        task.add_done_callback(app.state.jobs.discard)
        return detail(recording_id)

    @app.get("/api/recordings/{recording_id}", response_model=RecordingView)
    def get_recording(recording_id: str):
        return detail(recording_id)

    @app.get("/api/recordings/{recording_id}/audio")
    def audio(recording_id: str):
        row = require("recordings", recording_id)
        path = Path(row["file_path"])
        if not path.is_file():
            raise HTTPException(404, "Audiobestand ontbreekt.")
        return FileResponse(path, media_type=AUDIO_TYPES[path.suffix])

    @app.get("/api/recordings/{recording_id}/export")
    def export(recording_id: str):
        return JSONResponse(
            detail(recording_id, include_research=True),
            headers={"Content-Disposition": f'attachment; filename="bronspoor-{recording_id}.json"'},
        )

    @app.delete("/api/recordings/{recording_id}", status_code=204)
    def delete_recording(recording_id: str):
        row = require("recordings", recording_id)
        if row["status"] in ("queued", "transcribing"):
            raise HTTPException(409, "Wacht tot de transcriptie is voltooid.")
        Path(row["file_path"]).unlink(missing_ok=True)
        db.execute("DELETE FROM recordings WHERE id=?", (recording_id,))

    @app.patch("/api/segments/{segment_id}", response_model=SegmentView)
    def edit_segment(segment_id: str, body: SegmentEdit):
        require("segments", segment_id)
        db.execute("UPDATE segments SET text=? WHERE id=?", (body.text, segment_id))
        return require("segments", segment_id)

    @app.post(
        "/api/recordings/{recording_id}/claims",
        status_code=201,
        response_model=RecordingView,
        responses={
            200: {"description": "De volledige selectie is al gekoppeld aan een claim."},
            409: {"description": "Het bereik botst met een andere opgeslagen context."},
        },
    )
    def create_claim(recording_id: str, body: ClaimSpan | ClaimContext, response: Response):
        with db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM recordings WHERE id=?", (recording_id,)).fetchone() is None:
                raise HTTPException(404, "Niet gevonden.")
            if (
                isinstance(body, ClaimSpan)
                and conn.execute("SELECT 1 FROM segments WHERE id=?", (body.segment_id,)).fetchone() is None
            ):
                raise HTTPException(404, "Niet gevonden.")
            segments = context_segments(conn, recording_id)
            spans = checked_context(segments, body.spans if isinstance(body, ClaimContext) else [body])
            if existing_claim(conn, spans):
                response.status_code = 200
            else:
                segment_id, start, end, quote, snapshot = context_columns(spans)
                conn.execute(
                    """INSERT INTO claims (id,recording_id,segment_id,start_char,end_char,quote,context_spans,text,reason,query,origin)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        str(uuid4()),
                        recording_id,
                        segment_id,
                        start,
                        end,
                        quote,
                        snapshot,
                        quote,
                        "Handmatig gemarkeerd. Controleer de oorspronkelijke bron en context.",
                        quote.strip()[:300] if len(quote.strip()) >= 2 else "Context",
                        "manual",
                    ),
                )
        return detail(recording_id)

    @app.patch("/api/claims/{claim_id}/context", response_model=RecordingView)
    def extend_claim_context(claim_id: str, body: ClaimContext):
        with db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            claim = conn.execute("SELECT * FROM claims WHERE id=?", (claim_id,)).fetchone()
            if claim is None:
                raise HTTPException(404, "Niet gevonden.")
            recording_id = claim["recording_id"]
            segments = context_segments(conn, recording_id)
            spans = checked_context(segments, body.spans)
            original = claim_spans(claim)
            if context_is_stale(segments, original):
                raise HTTPException(
                    409, "De bestaande claim verwijst naar gewijzigd transcript. Maak een nieuwe selectie."
                )
            selected = {span.segment_id: span for span in spans}
            for span in original:
                covering = selected.get(span.segment_id)
                if (
                    covering is None
                    or covering.start_char > span.start_char
                    or covering.end_char < span.end_char
                ):
                    raise HTTPException(422, "Selecteer ook alle tekst van de bestaande claim.")
            other = existing_claim(conn, spans)
            if other and other != claim_id:
                raise HTTPException(
                    409, "Deze context hoort al bij een andere claim. Beide claims zijn behouden."
                )
            conn.execute(
                "UPDATE claims SET segment_id=?,start_char=?,end_char=?,quote=?,context_spans=? WHERE id=?",
                (*context_columns(spans), claim_id),
            )
        return detail(recording_id)

    @app.post("/api/recordings/{recording_id}/suggest", status_code=202, response_model=RecordingView)
    async def suggestions(recording_id: str):
        with db.connect() as conn:
            reserved = reserve_analysis(conn, recording_id, app.state.analysis.provider)
            if not reserved:
                row = conn.execute("SELECT status FROM recordings WHERE id=?", (recording_id,)).fetchone()
                if row is None:
                    raise HTTPException(404, "Niet gevonden.")
                if row["status"] != "ready":
                    raise HTTPException(409, "Het transcript is nog niet beschikbaar.")
        if reserved:
            app.state.analysis.schedule(recording_id)
        return detail(recording_id)

    @app.patch("/api/claims/{claim_id}", response_model=ClaimRecord)
    def edit_claim(claim_id: str, body: ClaimEdit | ClaimContentEdit | ClaimNarrativeEdit | ClaimStatusEdit):
        if isinstance(body, ClaimEdit):
            sql = "UPDATE claims SET text=?,reason=?,query=?,notes=?,status=? WHERE id=? RETURNING *"
            params = (body.text, body.reason, body.query, body.notes, body.status, claim_id)
        elif isinstance(body, ClaimStatusEdit):
            sql = "UPDATE claims SET status=? WHERE id=? RETURNING *"
            params = (body.status, claim_id)
        elif isinstance(body, ClaimContentEdit):
            sql = "UPDATE claims SET text=?,reason=?,query=?,notes=? WHERE id=? RETURNING *"
            params = (body.text, body.reason, body.query, body.notes, claim_id)
        else:
            sql = "UPDATE claims SET text=?,reason=?,notes=? WHERE id=? RETURNING *"
            params = (body.text, body.reason, body.notes, claim_id)
        row = db.one(sql, params)
        if row is None:
            raise HTTPException(404, "Niet gevonden.")
        row["spans"] = claim_spans(row)
        row.pop("context_spans")
        return row

    @app.delete("/api/claims/{claim_id}", status_code=204)
    def delete_claim(claim_id: str):
        require("claims", claim_id)
        db.execute("DELETE FROM claims WHERE id=?", (claim_id,))

    @app.post("/api/claims/{claim_id}/search", response_model=SearchResponse)
    async def search(claim_id: str, body: SearchRequest):
        # Save the submitted term before awaiting providers. An older result can
        # add sources to this claim, but cannot restore an older term.
        with db.connect() as conn:
            claim = conn.execute(
                "UPDATE claims SET query=? WHERE id=? RETURNING recording_id", (body.query, claim_id)
            ).fetchone()
            if claim is None:
                raise HTTPException(404, "Niet gevonden.")
            recording = conn.execute(
                "SELECT language FROM recordings WHERE id=?", (claim["recording_id"],)
            ).fetchone()
        result = await search_sources(
            body.query, subject=body.subject, language=recording["language"], contact=settings.source_contact
        )
        added = []
        with db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT id FROM claims WHERE id=?", (claim_id,)).fetchone():
                raise HTTPException(404, "De claim werd ondertussen verwijderd.")
            # An edited link still represents its original provider hit.
            previous_hits = {
                json.loads(row["provenance"]).get("url")
                for row in conn.execute(
                    "SELECT provenance FROM sources WHERE claim_id=? AND query<>''", (claim_id,)
                )
            }
            for source in result["sources"]:
                if source["url"] in previous_hits:
                    continue
                inserted = conn.execute(
                    """INSERT INTO sources (id,claim_id,title,url,excerpt,provider,query,retrieved_at,provenance)
                       VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(claim_id,url) DO NOTHING RETURNING id""",
                    (
                        str(uuid4()),
                        claim_id,
                        source["title"],
                        source["url"],
                        source["excerpt"],
                        source["provider"],
                        source["query"],
                        source["retrieved_at"],
                        json.dumps(source, ensure_ascii=False),
                    ),
                ).fetchone()
                if inserted is not None:
                    added.append(inserted["id"])
        return {
            "sources": db.all("SELECT * FROM sources WHERE claim_id=? ORDER BY rowid", (claim_id,)),
            "warnings": result["warnings"],
            "found": len(result["sources"]),
            "providers": result["providers"],
            "new_source_ids": added,
        }

    @app.get("/api/claims/{claim_id}/research")
    async def get_research(claim_id: str):
        with db.connect() as conn:
            conn.execute("BEGIN")
            snapshot = claim_snapshot(conn, claim_id)
            if snapshot is None:
                raise HTTPException(404, "Niet gevonden.")
            run = stored_research(conn, claim_id, snapshot[1])
        queries, topic, context_hint = snapshot[3]
        return {
            "run": run,
            "web_enabled": bool(settings.web_search_url),
            "ai_enabled": local_ollama(settings) is not None,
            "draft_queries": queries,
            "topic": topic,
            "run_consent_available": settings.research_run_consent,
            "permitted_hosts": settings.research_hosts,
            "context_hint": context_hint,
        }

    @app.post("/api/claims/{claim_id}/research", status_code=202, response_model=ResearchRun)
    async def start_research(claim_id: str, body: ResearchRequest):
        try:
            return app.state.research.start(claim_id, body)
        except KeyError as exc:
            raise HTTPException(404, "Niet gevonden.") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/claims/{claim_id}/sources", status_code=201, response_model=SourceView)
    def add_source(claim_id: str, body: SourceEdit):
        require("claims", claim_id)
        source_id = str(uuid4())
        existing = db.one("SELECT id FROM sources WHERE claim_id=? AND url=?", (claim_id, str(body.url)))
        if existing:
            raise HTTPException(409, "Deze bron is al gekoppeld.")
        db.execute(
            "INSERT INTO sources (id,claim_id,title,url,excerpt,notes,provider,query,retrieved_at,provenance) VALUES (?,?,?,?,?,?,'Handmatig','',?,?)",
            (
                source_id,
                claim_id,
                body.title,
                str(body.url),
                body.excerpt,
                body.notes,
                datetime.now(timezone.utc).isoformat(),
                json.dumps({"kind": "user_supplied", "url": str(body.url)}),
            ),
        )
        return require("sources", source_id)

    @app.patch("/api/sources/{source_id}", response_model=SourceView)
    def edit_source(source_id: str, body: SourceEdit):
        row = require("sources", source_id)
        duplicate = db.one(
            "SELECT id FROM sources WHERE claim_id=? AND url=? AND id<>?",
            (row["claim_id"], str(body.url), source_id),
        )
        if duplicate:
            raise HTTPException(409, "Deze bron is al gekoppeld.")
        # Preserve immutable provider metadata in provenance; visibly flag a changed URL.
        provider = row["provider"] if str(body.url) == row["url"] else "Handmatig"
        db.execute(
            "UPDATE sources SET title=?,url=?,excerpt=?,notes=?,provider=? WHERE id=?",
            (body.title, str(body.url), body.excerpt, body.notes, provider, source_id),
        )
        return require("sources", source_id)

    @app.delete("/api/sources/{source_id}", status_code=204)
    def delete_source(source_id: str):
        require("sources", source_id)
        db.execute("DELETE FROM sources WHERE id=?", (source_id,))

    return app


app = create_app()
