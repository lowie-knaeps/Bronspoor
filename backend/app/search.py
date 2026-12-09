import asyncio
import html
import logging
import re
import unicodedata
from datetime import datetime, timezone
from typing import Callable, Literal, TypedDict
from urllib.parse import quote

import httpx
from pydantic import ValidationError

from .models import ProviderSearchStats, RelevanceSignal, SourceMetadata, SourceRelevance, public_url

logger = logging.getLogger(__name__)
WIKI_LANGUAGES = {"nl", "de", "en"}
CANDIDATE_LIMIT = 12
STOP_WORDS = set(
    "aan alleen als bij dat de deze die dit een en er gaan geen het hoe hun in is kan kunnen "
    "maar met naar niet of om onder op over te tot uit van voor volgens was wat wel welke werd "
    "wij zijn zo zal worden word door ook that the and with for from how was what about are can "
    "this into on under or to der die das ein und mit zu im wie".split()
)
GENERAL_TERMS = set(
    "druk pressure belast belasting belastingen load loading tax taxes stress spanning power "
    "kracht force impact effect gevolgen invloed eigenschappen properties".split()
)
# Recognizable search variants, including some multiword technical relations.
# Generic terms such as "druk" deliberately do not expand into specialist terms.
VARIANTS = (
    ("staal", "steel", "steels", "staalsoorten", "wapeningsstaal", "reinforcing steel"),
    ("constructiestaal", "structural steel"),
    ("treksterkte", "tensile strength"),
    ("trekbelasting", "tensile loading", "tensile load", "trekbelastingen", "in tension", "op trek"),
    (
        "drukbelasting",
        "compressive loading",
        "compressive load",
        "drukbelastingen",
        "in compression",
        "op druk",
    ),
    ("druksterkte", "compressive strength"),
    ("trekproef", "trekproeven", "tensile test", "tensile tests"),
    ("drukproef", "drukproeven", "compression test", "compression tests"),
    ("rekgrens", "yield strength"),
    ("materiaalproef", "materiaalproeven", "materials testing", "material testing"),
    ("kookpunt", "boiling point", "boiling temperature"),
    ("bevolking", "population"),
)
RELATIONS = {"trekbelasting", "drukbelasting", "treksterkte", "druksterkte", "rekgrens", "kookpunt"}


class Candidate(TypedDict):
    title: str
    url: str
    excerpt: str
    provider: Literal["Wikipedia", "Crossref"]
    metadata: dict


class FoundSource(Candidate):
    query: str
    retrieved_at: str


class SearchBatch(TypedDict):
    sources: list[FoundSource]
    warnings: list[str]
    providers: list[ProviderSearchStats]


def tokens(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text.casefold())
    normalized = "".join(char for char in folded if not unicodedata.combining(char))
    return re.findall(r"[^\W\d_]+", normalized)


ALIAS_GROUP = {tuple(tokens(alias)): group for group in VARIANTS for alias in group}


def concepts(text: str) -> list[tuple[str, ...]]:
    words = tokens(text)
    result = []
    offset = 0
    while offset < len(words):
        for width in (2, 1):
            group = ALIAS_GROUP.get(tuple(words[offset : offset + width]))
            if group is not None and offset + width <= len(words):
                offset += width
                break
        else:
            word = words[offset]
            offset += 1
            if len(word) < 2 or word in STOP_WORDS or word in GENERAL_TERMS:
                continue
            group = (word,)
        if group not in result:
            result.append(group)
    return result


def term_in(group: tuple[str, ...], text: str) -> str | None:
    return next((term for term in group if f" {term} " in text), None)


def rank(
    candidate: Candidate, topics: list[tuple[str, ...]], supporting: list[tuple[str, ...]]
) -> tuple[SourceRelevance, bool]:
    title = " " + " ".join(tokens(candidate["title"])) + " "
    excerpt = " " + " ".join(tokens(candidate["excerpt"])) + " "
    description = " " + " ".join(tokens(candidate["metadata"].get("description") or "")) + " "
    signals = []
    for groups, kind in ((topics, "subject"), (supporting, "term")):
        for group in groups:
            signal_kind = "relation" if kind == "term" and group[0] in RELATIONS else kind
            if matched := term_in(group, title):
                signals.append(RelevanceSignal(kind=signal_kind, field="title", match=matched))
            elif matched := term_in(group, excerpt) or term_in(group, description):
                signals.append(RelevanceSignal(kind=signal_kind, field="description", match=matched))
    subjects = [signal for signal in signals if signal.kind == "subject"]
    evidence = [signal for signal in signals if signal.kind != "subject"]
    # Count a concept once. Weight a title match one point above the description;
    # subject carries two base points, relation two and a technical term one.
    base = {"subject": 2, "term": 1, "relation": 2}
    score = sum(base[signal.kind] + (signal.field == "title") for signal in signals)
    on_topic = bool(topics) and len(subjects) == len(topics)
    # Without a requested relation, a distinctive subject is sufficient.
    accepted = on_topic and (not supporting or (bool(evidence) and score >= 3))
    return SourceRelevance(score=score, signals=signals), accepted


def plain(value: object) -> str:
    return html.unescape(re.sub(r"<[^>]*>", "", value)).strip() if isinstance(value, str) else ""


def object_fields(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def array_items(value: object) -> list:
    return value if isinstance(value, list) else []


async def wikipedia(client: httpx.AsyncClient, query: str, language: str) -> list[Candidate | None]:
    base = f"https://{language}.wikipedia.org"
    response = await client.get(
        f"{base}/w/rest.php/v1/search/page", params={"q": query, "limit": CANDIDATE_LIMIT}
    )
    response.raise_for_status()
    pages = response.json()["pages"]
    if not isinstance(pages, list):
        raise ValueError("Ongeldige Wikipedia-kandidatenlijst.")
    return [
        {
            "title": plain(page["title"]),
            "url": f"{base}/wiki/{quote(page['key'], safe='')}",
            "excerpt": plain(page.get("excerpt") or page.get("description") or "")[:1500],
            "provider": "Wikipedia",
            "metadata": {
                "language": language,
                "description": plain(page.get("description")) or None,
                "source_type": "encyclopedia",
            },
        }
        if isinstance(page, dict)
        and plain(page.get("title"))
        and isinstance(page.get("key"), str)
        and page["key"]
        else None
        for page in pages
    ]


async def crossref(client: httpx.AsyncClient, query: str) -> list[Candidate | None]:
    response = await client.get(
        "https://api.crossref.org/works", params={"query.bibliographic": query, "rows": CANDIDATE_LIMIT}
    )
    response.raise_for_status()
    items = response.json()["message"]["items"]
    if not isinstance(items, list):
        raise ValueError("Ongeldige Crossref-kandidatenlijst.")
    candidates = []
    for item in items:
        if not isinstance(item, dict):
            candidates.append(None)
            continue
        doi = item.get("DOI", "")
        titles = item.get("title")
        if (
            not isinstance(doi, str)
            or not re.fullmatch(r"10\.\d{4,9}/\S+", doi)
            or not isinstance(titles, list)
            or not titles
            or not isinstance(titles[0], str)
        ):
            candidates.append(None)
            continue
        title = plain(titles[0])
        if not title:
            candidates.append(None)
            continue
        excerpt = plain(item.get("abstract") or "")
        date_parts = array_items(object_fields(item.get("published") or item.get("issued")).get("date-parts"))
        first_date = array_items(date_parts[0]) if date_parts else []
        authors = [
            " ".join(filter(None, (plain(author.get("given")), plain(author.get("family")))))
            for author in array_items(item.get("author"))[:3]
            if isinstance(author, dict)
        ]
        candidates.append(
            {
                "title": title,
                "url": f"https://doi.org/{quote(doi, safe='/')}",
                "excerpt": excerpt,
                "provider": "Crossref",
                "metadata": {
                    "doi": doi,
                    "year": first_date[0] if first_date and type(first_date[0]) is int else None,
                    "authors": list(filter(None, authors)),
                    "publication": plain(next(iter(array_items(item.get("container-title"))), "")),
                    "organization": plain(item.get("publisher")) or None,
                    "source_type": plain(item.get("type")) or None,
                    "original_url": public_url(
                        object_fields(object_fields(item.get("resource")).get("primary")).get("URL")
                    )
                    or public_url(item.get("URL")),
                },
            }
        )
    return candidates


async def search_sources(
    query: str,
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    subject: str | None = None,
    language: str | None = None,
    contact: str = "",
    audit: Callable[[dict], None] | None = None,
    timeout: float = 12,
    include_crossref: bool = True,
) -> SearchBatch:
    wiki_language = language if language in WIKI_LANGUAGES else "nl"
    agent = "BronspoorPrototype/0.2"
    if contact:
        agent += f" ({contact})"
    # Send exactly the edited query to both providers. The optional subject helps score it.
    query_concepts = concepts(query)
    topics = concepts(subject) if subject is not None else query_concepts[:1]
    supporting = [concept for concept in query_concepts if concept not in topics]
    async with httpx.AsyncClient(
        timeout=timeout, headers={"User-Agent": agent}, transport=transport
    ) as client:
        jobs = {"Wikipedia": wikipedia(client, query, wiki_language)}
        if include_crossref:
            jobs["Crossref"] = crossref(client, query)
        results = await asyncio.gather(*jobs.values(), return_exceptions=True)
    sources, warnings, providers = [], [], []
    timestamp = datetime.now(timezone.utc).isoformat()
    for provider, result in zip(jobs, results, strict=True):
        if isinstance(result, asyncio.CancelledError):
            raise result
        if isinstance(result, BaseException):
            if not isinstance(
                result, (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, IndexError)
            ):
                raise result
            status = (
                f" (HTTP {result.response.status_code})" if isinstance(result, httpx.HTTPStatusError) else ""
            )
            logger.warning("Source provider failed: %s%s (%s)", provider, status, type(result).__name__)
            warning = f"{provider} gaf geen bruikbaar antwoord{status}. Probeer later opnieuw."
            warnings.append(warning)
            providers.append(
                ProviderSearchStats(
                    provider=provider,
                    query=query,
                    requested=CANDIDATE_LIMIT,
                    received=None,
                    relevant=None,
                    filtered=None,
                    error=warning,
                )
            )
            continue
        accepted_sources = []
        for candidate in result:
            if candidate is None:
                if audit:
                    audit(
                        dict(
                            provider=provider,
                            query=query,
                            title=None,
                            accepted=False,
                            reason="Onbruikbare metadata",
                        )
                    )
                continue
            relevance, accepted = rank(candidate, topics, supporting)
            reason = None
            url = public_url(candidate["url"])
            if url is None:
                accepted = False
                reason = "Onbruikbare providerlink"
            if accepted and url is not None:
                candidate["url"] = url
                candidate["metadata"]["relevance"] = relevance.model_dump()
                try:
                    SourceMetadata.model_validate(candidate["metadata"])
                except ValidationError:
                    accepted = False
                    reason = "Onbruikbare metadata"
            if audit:
                audit(
                    dict(
                        provider=provider,
                        query=query,
                        title=candidate["title"],
                        url=candidate["url"],
                        accepted=accepted,
                        reason=reason
                        or ("Voldoende signalen" if accepted else "Onvoldoende onderwerp- of vaktermoverlap"),
                        **relevance.model_dump(),
                    )
                )
            if accepted:
                accepted_sources.append(
                    ((relevance.score, sum(s.field == "title" for s in relevance.signals)), candidate)
                )
        accepted_sources.sort(key=lambda item: item[0], reverse=True)
        sources.extend(
            {**candidate, "excerpt": candidate["excerpt"][:1500], "query": query, "retrieved_at": timestamp}
            for _, candidate in accepted_sources
        )
        providers.append(
            ProviderSearchStats(
                provider=provider,
                query=query,
                requested=CANDIDATE_LIMIT,
                received=len(result),
                relevant=len(accepted_sources),
                filtered=len(result) - len(accepted_sources),
            )
        )
    return {"sources": sources, "warnings": warnings, "providers": providers}
