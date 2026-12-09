"""Run public evaluation cases locally without modifying the ordinary database."""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from httpx import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import Settings
from app.main import create_app
from app.suggestions import heuristic_suggestions, suggest


def detect(settings, cases):
    results = {}
    for offset in range(0, len(cases), 4):
        segments = [
            {"id": name, "text": claim}
            for name, _, claim, *_ in cases[offset : offset + 4]
        ]
        started = time.monotonic()
        try:
            _, proposals = asyncio.run(suggest(settings, segments))
            error = None
        except (HTTPError, KeyError, TypeError, ValueError, TimeoutError) as exc:
            proposals, error = [], type(exc).__name__
        elapsed = round(time.monotonic() - started, 2)
        simple = {
            span.segment_id
            for item in heuristic_suggestions(segments)
            for span in item.spans
        }
        for segment in segments:
            name = segment["id"]
            hit = next(
                (
                    item
                    for item in proposals
                    if [span.segment_id for span in item.spans] == [name]
                ),
                None,
            )
            results[name] = {
                "selected": bool(hit),
                "statement": hit.statement if hit else None,
                "query": hit.query if hit else None,
                "heuristic": name in simple,
                "batch_seconds": elapsed,
                "error": error,
            }
    return results


def research(client, name):
    started = time.monotonic()
    options = client.get(f"/api/claims/{name}/research").json()
    terms = options["draft_queries"]
    response = client.post(
        f"/api/claims/{name}/research",
        json={
            "queries": terms,
            "topic": options["topic"],
            "allow_discovered_hosts": True,
        },
    )
    response.raise_for_status()
    while True:
        run = client.get(f"/api/claims/{name}/research").json()["run"]
        if run["phase"] in {"completed", "failed"}:
            break
        time.sleep(0.35)
    evidence = {item["block_id"]: item for item in run["findings"]}
    return {
        "queries": terms,
        "topic": options["topic"],
        "seconds": round(time.monotonic() - started, 2),
        "label": run["label"],
        "outcome": run["outcome"],
        "summary": run["summary"],
        "error": run["error"],
        "stages_ms": run["stages_ms"],
        "searches": run["searches"],
        "sources": run["sources"],
        "segments": len(run["blocks"]),
        "citations": [
            {
                "source": block["source"]["url"],
                "title": block["source"]["title"],
                "heading": block["heading"],
                "text": block["text"],
                "finding": evidence[block["id"]],
            }
            for block in run["blocks"]
            if block["id"] in evidence
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("set", choices=["development", "holdout", "regression"])
    parser.add_argument("--provider", required=True, help="Local live SearXNG base URL")
    parser.add_argument(
        "--report",
        type=Path,
        required=True,
        help="Path for an append-only JSONL report",
    )
    parser.add_argument("--limit", type=int)
    parser.add_argument("--case", action="append", help="Run only these named cases")
    args = parser.parse_args()
    fixture = Path(__file__).with_name(f"research-eval-{args.set}.json")
    cases = json.loads(fixture.read_text(encoding="utf-8"))
    if args.case:
        cases = [row for row in cases if row[0] in args.case]
        if len(cases) != len(set(args.case)):
            parser.error("An evaluation case was not found in the selected set.")
    cases = cases[: args.limit]
    with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        settings = Settings(
            data_dir=Path(directory),
            web_search_url=args.provider,
            research_run_consent=True,
            ollama_model="qwen3:4b-instruct",
            ollama_timeout=55,
            research_deadline=78,
            research_search_timeout=7,
            research_page_timeout=6,
        )
        detection = detect(settings, cases)
        print("Detection complete", flush=True)
        app = create_app(settings)
        with (
            TestClient(app) as client,
            args.report.open("a", encoding="utf-8") as report,
        ):
            db = app.state.db
            for name, domain, statement, expected, criterion in cases:
                # Test retrieval independently of whether claim detection selected the fixture.
                db.execute(
                    "INSERT INTO recordings (id,name,file_path,status,language) VALUES (?,?,?,'ready','en')",
                    (name, name, "unused"),
                )
                db.execute(
                    "INSERT INTO segments (id,recording_id,start,end,text) VALUES (?,?,0,1,?)",
                    (name, name, statement),
                )
                db.execute(
                    "INSERT INTO claims (id,recording_id,segment_id,start_char,end_char,quote,text,reason,query,origin) "
                    "VALUES (?,?,?,0,?,?,?,'Controleer de bron.','original source', 'manual')",
                    (name, name, name, len(statement), statement, statement),
                )
                record = {
                    "name": name,
                    "domain": domain,
                    "claim": statement,
                    "expected": expected,
                    "criterion": criterion,
                    "detection": detection[name],
                    **research(client, name),
                }
                report.write(json.dumps(record, ensure_ascii=False) + "\n")
                report.flush()
                print(
                    name,
                    record["label"] or record["outcome"],
                    record["seconds"],
                    flush=True,
                )


if __name__ == "__main__":
    main()
