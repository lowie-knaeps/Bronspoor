import asyncio

import pytest

from app import research
from app.config import Settings
from app.db import Database
from app.research import (
    ModelAssessment,
    ModelEvidence,
    ResearchBlock,
    ResearchRun,
    ResearchService,
    ResearchSource,
)
from app.research_pages import ArticleText, evidence_blocks
from app.research_queries import contextual_plan, research_plan
from app.research_values import measurement_agrees
from app.suggestions import heuristic_suggestions


@pytest.mark.parametrize(
    ("statement", "kept", "removed", "topic"),
    [
        ("Probe 11 first landed in 2010.", "Probe 11", "2010", "web"),
        ("Lutetia is the capital of Gaul.", "Gaul", "Lutetia", "web"),
        ("Speed in vacuum is exactly 200,000 meters per second.", "vacuum", "200,000", "science"),
        ("The population was 4 million in 2024.", "2024", "4 million", "general"),
    ],
)
def test_neutral_drafts_keep_scope_without_repeating_the_disputed_value(statement, kept, removed, topic):
    queries, profile = research_plan(statement, statement, None)
    assert profile == topic
    assert len(queries) == 2 and queries[0] != queries[1]
    assert kept.lower() in queries[0].lower()
    assert all(removed.lower() not in query.lower() for query in queries)


def test_contextual_draft_uses_clear_reference_without_sending_the_previous_question():
    statement = "It was first introduced in 1990."
    previous = "When did Eastport Transit introduce it for the first time?"
    queries, _, cue = contextual_plan(statement, "", None, previous)
    assert cue == "Eastport Transit"
    assert all(cue.lower() in query.lower() for query in queries)
    assert all("1990" not in query and previous not in query for query in queries)
    assert contextual_plan(statement, "", None, "Did Eastport Transit replace Winfield Rail?")[2] is None


def test_result_explains_the_gap_without_creating_a_finding():
    source = ResearchSource(title="Archive", url="https://archives.example/record", provider="Web")
    block = ResearchBlock(id="B1", source=source, heading="Timeline", text="The route opened in 1835.")
    run = ResearchRun(
        id="run",
        phase="analyzing",
        started_at="2026-01-01",
        queries=["route lines"],
        statement="The route had two lines in 1830.",
        blocks=[block],
    )
    research.apply_assessment(run, ModelEvidence(findings=[], missing=["period"]))
    assert run.label == "insufficient"
    assert run.findings == []
    assert "1 pagina" in run.explanation
    assert "bedoelde periode" in run.explanation


@pytest.mark.parametrize(
    ("text", "accepted"),
    [
        ("The team was supposed to open the hall. It held a briefing.", False),
        ("The team was supposed to open the hall, but the opening was cancelled.", True),
    ],
)
def test_intended_event_does_not_by_itself_prove_a_result(text, accepted):
    source = ResearchSource(title="Archive", url="https://archives.example/record", provider="Web")
    block = ResearchBlock(id="B1", source=source, heading="Timeline", text=text)
    evidence = ModelEvidence(
        findings=[
            ModelAssessment(
                block_id=block.id,
                relation="contradicting",
                entity="match",
                region="not_applicable",
                metric="match",
                period="not_applicable",
                reason="De opening ging niet door.",
            )
        ]
    )
    assessment = research.validate_assessment(evidence, {"B1"}, "The team opened the hall.", [block])
    assert bool(assessment.findings) == accepted


def test_extraction_of_generic_containers_and_table_rows_ignores_hidden_content():
    parser = ArticleText()
    parser.feed(
        "<main><h1>Research</h1><div>On 6 May 1978 the bridge <b>opened to traffic</b>."
        "<br>The opening was recorded in the municipal archive.</div>"
        "<table><tr><th>Speed of light in vacuum</th><td>299,792,458 m/s</td></tr></table>"
        '<div aria-hidden="true"><div>Hidden invented event date 2000.</div></div></main>'
    )
    assert any("opened to traffic" in text for _, text in parser.blocks)
    assert any("vacuum 299,792,458 m/s" in text for _, text in parser.blocks)
    assert all("invented" not in text for _, text in parser.blocks)


def test_dated_passage_outranks_name_mentions_even_if_its_year_disagrees():
    parts = [
        ("Institute opened museum", "The museum later introduced its first audio guide for visitors."),
        ("Institute opened museum", "The institute opened the museum on 6 May 1978."),
    ]
    results = evidence_blocks(parts, ["institute opened museum"], "The institute opened the museum in 1980.")
    assert results[0] == parts[1]


def test_comparison_draft_keeps_both_variables_without_implying_the_direction():
    queries, _ = research_plan("The mixture contains more nitrogen than oxygen.", "", "scientific")
    assert all("nitrogen" in query and "oxygen" in query for query in queries)
    assert all("more" not in query and "than" not in query for query in queries)


def test_query_removes_disputed_value_and_leaves_measurement_unit_for_retrieval():
    queries, _ = research_plan("The crane could lift approximately 15 metric tons.", "", None)
    assert all("metric tons" in query and "15" not in query for query in queries)


def test_query_does_not_turn_a_denial_into_an_affirmation():
    queries, _ = research_plan("The territory has no permanent rivers.", "", None)
    assert all("permanent rivers" in query and "has" not in query.split() for query in queries)


@pytest.mark.parametrize(
    ("role", "observed", "relation", "accepted"),
    [
        ("event_date", "6 May 1978", "contradicting", True),
        ("event_date", "6 May 1978", "supporting", False),
        ("publication_date", "6 May 1978", "contradicting", False),
        ("scope_period", "6 May 1978", "contradicting", False),
        ("event_date", "8 July 1969", "contradicting", False),
    ],
)
def test_event_date_and_publication_date_are_distinct(role, observed, relation, accepted):
    source = ResearchSource(title="Archive", url="https://archives.example/record", provider="Web · SearXNG")
    block = ResearchBlock(id="B1", source=source, heading="Record", text="The bridge opened on 6 May 1978.")
    finding = ModelAssessment(
        block_id="B1",
        entity="match",
        region="not_applicable",
        metric="match",
        period="match",
        reason="The archive gives the date of the opening.",
        value_role=role,
        observed=observed,
        relation=relation,
    )
    result = research.validate_assessment(
        ModelEvidence(findings=[finding]),
        {"B1"},
        "The bridge opened in 1980.",
        [block],
    )
    assert bool(result.findings) == accepted


def test_measurement_distinguishes_units_and_uncertainty():
    assert measurement_agrees("Distance is exactly 1 kilometre.", "1000 metres", True, "1000 metres")
    assert not measurement_agrees(
        "Distance is exactly 1 kilometre.", "1000 metres", True, "estimated 1000 metres"
    )
    assert not measurement_agrees(
        "Distance is exactly 1 kilometre.", "1000 kilograms", False, "1000 kilograms"
    )
    assert measurement_agrees(
        "The load is about 150 metric tons.", "149.59 tonnes", True, "estimated 149.59 tonnes"
    )


def test_dated_clause_checks_actor_object_and_actual_event():
    source = ResearchSource(
        title="Press statement", url="https://archive.example/article", provider="Web · SearXNG"
    )
    claim = "The Institute introduced the first Atlas in 1980."
    block = ResearchBlock(
        id="B1",
        source=source,
        heading="Release",
        text="PARIS—6 May 1978—The Institute today introduced Atlas, a guide for all visitors.",
    )
    result = research.dated_statement_witness(claim, [block])
    assert result and result.findings[0].relation == "contradicting"
    assert result.findings[0].observed == "6 May 1978"
    for text in [
        "PARIS—6 May 1978—The Museum today introduced Atlas.",
        "PARIS—6 May 1978—The Institute today introduced Atlas II.",
        "PARIS—6 May 1978—The Institute will introduce Atlas.",
        "PARIS—6 May 1989—The Institute today introduced Atlas.",
        "In a report dated 6 May 1978 the Institute introduced Atlas.",
    ]:
        assert research.dated_statement_witness(claim, [block.model_copy(update={"text": text})]) is None


def test_unquantified_fact_can_be_detected_and_question_is_ignored():
    pieces = [
        {"id": "a", "text": "Bergen is located in Norway."},
        {"id": "b", "text": "Is the capital of Spain Madrid?"},
    ]
    assert [item.spans[0].segment_id for item in heuristic_suggestions(pieces)] == ["a"]


def test_single_fallback_remains_within_budget_and_requires_consent(tmp_path, monkeypatch):
    candidates = ["https://publisher.example/press/launch", "https://archive.example/press/launch"]
    queries, reads = [], []

    async def web(url, query, timeout):
        queries.append(query)
        position = len(queries) - 1
        return [
            ResearchSource(
                title="Probe official launch", url=candidates[position], provider="Web · SearXNG", query=query
            )
        ]

    async def builtin(query, **options):
        return {"sources": [], "providers": [], "warnings": []}

    async def page(url, hosts, timeout):
        reads.append((url, hosts))
        return url, "2026-01-01", "Probe official launch", []

    monkeypatch.setattr(research, "web_search", web)
    monkeypatch.setattr(research, "search_sources", builtin)
    monkeypatch.setattr(research, "fetch_page", page)

    async def run(allow):
        service = ResearchService(
            Database(tmp_path / "test.sqlite3"),
            Settings(
                web_search_url="http://127.0.0.1:8080",
                research_hosts=(),
            ),
            asyncio.Lock(),
        )
        monkeypatch.setattr(service, "save", lambda *_: None)
        result = ResearchRun(
            id="run",
            phase="searching",
            statement="Probe launched.",
            started_at="now",
            queries=["probe launch", "official probe launch"],
            allow_discovered_hosts=allow,
        )
        await service.run("claim", result, "en", [], False)
        return result

    blocked = asyncio.run(run(False))
    assert len(queries) == 2 and reads == [] and blocked.outcome == "extraction_blocked"
    queries.clear()
    allowed = asyncio.run(run(True))
    assert len(queries) == 2 and len(reads) == 2 and allowed.outcome == "insufficient_evidence"
    assert [hosts for _, hosts in reads] == [("publisher.example",), ("archive.example",)]
