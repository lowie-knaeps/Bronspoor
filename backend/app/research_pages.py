import asyncio
import ipaddress
import re
import socket
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin

import httpx

from .models import public_url
from .research_queries import DATE

MAX_PAGE_BYTES = 1_500_000
IGNORE_TAGS = {"script", "style", "nav", "footer", "aside", "noscript", "svg", "template", "iframe", "form"}
BLOCK_TAGS = {"title", "p", "li", "blockquote", "dd", "dt", "time", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}
CONTAINERS = {"main", "article", "section", "div"}
VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
INSTRUCTION_TEXT = re.compile(
    r"\b(?:ignore (?:all |any )?(?:prior|previous|system) (?:instructions|prompts)|"
    r"negeer (?:alle )?(?:eerdere|vorige) instructies|system prompt)\b",
    re.I,
)
EVIDENCE_FILLER = {
    "the",
    "and",
    "for",
    "was",
    "were",
    "first",
    "this",
    "from",
    "with",
    "official",
    "source",
    "primary",
    "data",
    "research",
    "definition",
    "study",
    "measurement",
    "comparison",
    "van",
    "het",
    "een",
    "voor",
    "dat",
    "bron",
    "eerste",
}


def evidence_score(heading: str, fragment: str, query: str, statement: str = "") -> int:
    terms = set(re.findall(r"[^\W\d_]{3,}", query.lower())) - EVIDENCE_FILLER
    claim_terms = set(re.findall(r"[^\W\d_]{3,}", statement.lower())) - EVIDENCE_FILLER
    words = set(re.findall(r"[^\W\d_]{3,}", fragment.lower()))
    heading_words = set(re.findall(r"[^\W\d_]{3,}", heading.lower()))
    score = 3 * len(terms & words) + len(terms & heading_words) + len((claim_terms - terms) & words)
    if DATE.search(statement) and DATE.search(fragment) and len(terms & words) >= 2:
        # A conflicting observed year must be as competitive as the asserted year.
        score += 12
    if "\n2. " in fragment and len(terms & heading_words) >= 2:
        score += 15
    return score


class ArticleText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ignored: list[str] = []
        self.tag = ""
        self.heading = ""
        self.title = ""
        self.parts: list[str] = []
        self.blocks: list[tuple[str, str]] = []
        self.lists: list[int | None] = []
        self.prefix = ""
        self.bold = False
        self.has_plain_text = False
        self.containers: list[tuple[str, list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag not in VOID_TAGS and (
            self.ignored
            or tag in IGNORE_TAGS
            or "hidden" in attributes
            or attributes.get("aria-hidden") == "true"
            or attributes.get("role") in {"navigation", "complementary", "banner", "contentinfo"}
            or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attributes.get("style") or "", re.I)
        ):
            self.ignored.append(tag)
        if self.ignored:
            return
        if tag in {"ol", "ul"}:
            self.lists.append(0 if tag == "ol" else None)
        if tag in CONTAINERS:
            self.flush_container()
            self.containers.append((tag, []))
        if tag in BLOCK_TAGS:
            self.flush_container()
            self.finish()
            self.tag = tag
            if tag == "li" and self.lists and (position := self.lists[-1]) is not None:
                self.lists[-1] = position + 1
                self.prefix = f"{position + 1}. "
        elif tag in {"br", "td", "th"}:
            self.handle_data(" ")
        elif tag in {"strong", "b"}:
            self.bold = True

    def handle_endtag(self, tag: str) -> None:
        if self.ignored:
            if tag == self.ignored[-1]:
                self.ignored.pop()
            return
        if tag == self.tag:
            self.finish()
        if tag in {"strong", "b"}:
            self.bold = False
        if tag in {"ol", "ul"} and self.lists:
            self.lists.pop()
        if tag in CONTAINERS and self.containers and self.containers[-1][0] == tag:
            self.flush_container()
            self.containers.pop()

    def handle_data(self, data: str) -> None:
        if self.tag and not self.ignored:
            self.parts.append(data)
            if not self.bold and data.strip():
                self.has_plain_text = True
        elif self.containers and not self.ignored:
            self.containers[-1][1].append(data)

    def flush_container(self) -> None:
        if self.containers:
            parts = self.containers[-1][1]
            text = " ".join("".join(parts).split())
            if len(text) >= 24 and not INSTRUCTION_TEXT.search(text):
                self.blocks.append((self.heading, text))
            parts.clear()

    def finish(self) -> None:
        text = " ".join("".join(self.parts).split())
        if text and self.tag == "title":
            self.title = text[:300]
        elif text and (
            self.tag.startswith("h") or (self.tag == "p" and not self.has_plain_text and len(text) < 90)
        ):
            self.heading = text[:240]
        elif text and (len(text) >= 24 or self.prefix or self.tag == "time"):
            self.blocks.append((self.heading, self.prefix + text))
        self.parts.clear()
        self.prefix = ""
        self.tag = ""
        self.has_plain_text = False


def allowed_page(value: str, hosts: tuple[str, ...]) -> httpx.URL:
    safe = public_url(value)
    if safe is None or any(ord(char) < 32 for char in value):
        raise ValueError("Ongeldige bronlink.")
    url = httpx.URL(safe)
    if url.scheme != "https" or url.port is not None or url.host not in hosts:
        raise ValueError("Bron staat buiten de toegestane HTTPS-domeinen.")
    return url.copy_with(fragment=None)


async def public_addresses(host: str) -> list[str]:
    records = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(record[4][0] for record in records))
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if (
            not ip.is_global
            or ip.is_multicast
            or (
                isinstance(ip, ipaddress.IPv6Address)
                and (
                    ip.ipv4_mapped
                    or ip.sixtofour
                    or ip.teredo
                    or ip in ipaddress.IPv6Network("64:ff9b::/96")
                    or ip in ipaddress.IPv6Network("64:ff9b:1::/48")
                )
            )
        ):
            raise ValueError("Bron verwijst naar een niet-publiek adres.")
    if not addresses:
        raise ValueError("Geen publiek adres voor de bron gevonden.")
    return sorted(addresses, key=lambda address: ":" in address)


async def fetch_page(
    value: str, hosts: tuple[str, ...], timeout: float, *, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[str, str, str, list[tuple[str, str]]]:
    # Give each hop a fresh connection. Connect to the checked IP, but retain the
    # original Host header and TLS hostname for certificate verification.
    async with httpx.AsyncClient(
        timeout=timeout,
        trust_env=False,
        limits=httpx.Limits(max_keepalive_connections=0),
        transport=transport,
    ) as client:
        for _ in range(4):
            url = allowed_page(value, hosts)
            addresses = await public_addresses(url.host)
            async with client.stream(
                "GET",
                url.copy_with(host=addresses[0]),
                headers={
                    "Host": url.host,
                    "Accept-Encoding": "identity",
                    "User-Agent": "BronspoorPrototype/0.3",
                },
                extensions={"sni_hostname": url.host},
            ) as response:
                if response.is_redirect:
                    value = urljoin(str(url), response.headers["location"])
                    redirect = httpx.URL(value)
                    if (
                        url.host == "www.nature.com"
                        and url.path.startswith("/articles/")
                        and not url.params.get("error")
                        and redirect.scheme == "https"
                        and redirect.host == "idp.nature.com"
                        and redirect.path == "/authorize"
                        and redirect.params.get("redirect_uri") == str(url)
                    ):
                        # Retry the public cookie-free article on the same host.
                        # Never contact the identity service or relax the allowlist.
                        value = str(url.copy_merge_params({"error": "cookies_not_supported"}))
                    continue
                response.raise_for_status()
                if response.headers.get("content-type", "").split(";")[0].strip().lower() != "text/html":
                    raise ValueError("Deze bron levert geen leesbare HTML-pagina.")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ValueError("Deze bron levert een niet-ondersteunde compressie.")
                data = bytearray()
                async for chunk in response.aiter_raw():
                    if len(data) + len(chunk) > MAX_PAGE_BYTES:
                        raise ValueError("De pagina overschrijdt de downloadlimiet.")
                    data.extend(chunk)
                parser = ArticleText()
                parser.feed(data.decode(response.encoding or "utf-8", errors="replace"))
                parser.close()
                parser.finish()
                return str(url), datetime.now(timezone.utc).isoformat(), parser.title, parser.blocks
    raise ValueError("Te veel doorverwijzingen.")


def evidence_blocks(
    parts: list[tuple[str, str]], queries: list[str], statement: str = ""
) -> list[tuple[str, str]]:
    query = " ".join(queries)
    ranked = []
    for index, (heading, text) in enumerate(parts):
        if text.startswith("1. "):
            entries = [text]
            for next_heading, entry in parts[index + 1 : index + 5]:
                if next_heading != heading or not entry.startswith(f"{len(entries) + 1}. "):
                    break
                entries.append(entry)
            if len(entries) > 1:
                text = "\n".join(entries)
        # Keep whole sentences or list entries within the input budget.
        fragments = [text] if len(text) <= 460 else re.split(r"(?<=[.!?])\s+", text)
        for fragment in fragments:
            if INSTRUCTION_TEXT.search(fragment):
                continue
            score = evidence_score(heading, fragment, query, statement)
            if 0 < len(fragment) <= 460:
                ranked.append((score, index, heading, fragment))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    selected = [item for item in ranked if item[0]][:5]
    # A translated or paraphrased source can have zero shared words.
    # Keep one bounded candidate for semantic evaluation on an otherwise empty page.
    return [(heading, fragment) for _, _, heading, fragment in (selected or ranked[:1])]
