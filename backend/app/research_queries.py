import re
from typing import Literal

ResearchTopic = Literal["web", "science", "general"]

MONTH = (
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"januari|februari|maart|mei|juni|juli|augustus|oktober"
)
YEAR = r"(?:1[0-9]{3}|20[0-9]{2})"
DATE = re.compile(
    rf"\b(?:\d{{1,2}}\s+(?:{MONTH})\s+{YEAR}|(?:{MONTH})\s+\d{{1,2}},?\s+{YEAR}|"
    rf"{YEAR}[-/]\d{{1,2}}[-/]\d{{1,2}}|(?:{MONTH})\s+{YEAR}|{YEAR})\b",
    re.I,
)
QUANTITY = re.compile(
    r"\b\d+(?:(?:[.,]\d+)|(?:[ \u00a0]\d{3}\b))*\s*(?=%|°|"
    r"(?:percent|procent|people|inhabitants|inwoners|meters?|metres?|kilometers?|km|m/s|"
    r"metric\s+tons?|tons?|tonnes?|kilos?|kg|cm|million|billion|miljoen|miljard|euros?|dollars?|seconds?|uren|hours?)\b)",
    re.I,
)
CAPITAL = re.compile(r"\b(?:the\s+)?(?:capital(?: city)?|hoofdstad)\s+(?:of|van)\s+([^.,!?]+)", re.I)
NEGATION = re.compile(r"\b(?:not|never|no longer|no|didn't|doesn't|wasn't|isn't|niet|nooit|geen)\b", re.I)
REFERENCE = re.compile(r"^(?:he|she|they|it|that|this|there|hij|zij|ze|het|dat|dit|daar)\b", re.I)
NAMED_PHRASE = re.compile(r"\b[A-ZÀ-ÖØ-Þ][\w’.-]*(?:\s+[A-ZÀ-ÖØ-Þ][\w’.-]*){0,3}\b")
QUESTION_WORD = re.compile(
    r"^(?:who|when|where|why|what|how|did|does|was|were|is|which|"
    r"wie|wanneer|waar|waarom|wat|hoe|was|welke)$",
    re.I,
)
COMPARISON = re.compile(
    r"\b(?:deeper|higher|lower|longer|shorter|more|less|taller|older|younger)\s+than\b|"
    r"\b(?:dieper|hoger|lager|langer|korter|meer|minder|ouder|jonger)\s+dan\b",
    re.I,
)
QUANTIFIER_COMPARISON = re.compile(
    r"\b(?:more|less|fewer)\s+([^.!?]{1,60}?)\s+than\b|"
    r"\b(?:meer|minder)\s+([^.!?]{1,60}?)\s+dan\b",
    re.I,
)


def research_plan(statement: str, hint: str, claim_type: str | None) -> tuple[list[str], ResearchTopic]:
    # Keep identifiers (Apollo 11, model numbers) unless the number is a date
    # or explicitly a measured value. Known time series keep their scope.
    comparison_period = re.search(
        r"\b(?:from|between|since|vanaf|tussen|sinds|van)\s+"
        + YEAR
        + r"|\b(?:rate|GDP|inflation|inflatie|population|bevolking|omzet|ranglijst|ranking|"
        r"most[ -](?:streamed|sold|visited)|meest gestreamde)\b",
        statement,
        re.I,
    )
    event = re.search(
        r"\b(?:introduced|announced|launched|founded|landed|opened|established|won|fell|"
        r"occurred|circulated|adopted|held|sank|signed|published|began|ended|built|"
        r"introduceerde|geïntroduceerd|aangekondigd|opgericht|landde|geopend|ingevoerd|won)\b",
        statement,
        re.I,
    )
    science = claim_type == "scientific" or bool(
        re.search(
            r"\b(?:study|studie|research|onderzoekers|estimated|schatting|vacuum|vacuüm|"
            r"experiment|species|fossil|concentration|wavelength)\b",
            statement,
            re.I,
        )
    )
    capital = CAPITAL.search(statement)
    if capital:
        neutral = f"{capital[1].strip()} capital city"
        suffix, topic = "government official source", "web"
    else:
        neutral = DATE.sub(" ", statement) if event or not comparison_period else statement
        if NEGATION.search(neutral):
            neutral = re.sub(r"\b(?:did|do|does|has|have|heeft|hebben)\b", " ", neutral, flags=re.I)
        neutral = NEGATION.sub(" ", QUANTITY.sub(" ", neutral))
        neutral = QUANTIFIER_COMPARISON.sub(lambda match: f" {match[1] or match[2]} comparison ", neutral)
        neutral = COMPARISON.sub(" comparison ", neutral)
        neutral = re.sub(r"\b(?:above|below)\s+sea level\b", " elevation sea level ", neutral, flags=re.I)
        neutral = re.sub(
            r"\b(?:in|on|op|van|at)\s*$",
            "",
            neutral.rstrip(" .!?;,"),
            flags=re.I,
        )
        neutral = re.sub(
            r"\b(?:exactly|approximately|about|precies|circa|ongeveer|roughly)\b", " ", neutral, flags=re.I
        )
        neutral = re.sub(
            r"\b(?:in|on|op|van|at|was|were|is|of|the|een|de|het)\s*$", "", neutral.strip(), flags=re.I
        )
        neutral = re.sub(r"(?<=\w)['’]s\b", "", neutral, flags=re.I)
        neutral = " ".join(re.findall(r"[^\W_]+(?:[./’-][^\W_]+)*", neutral, flags=re.UNICODE))
        topic = "science" if science else "web" if event or claim_type == "historical" else "general"
        suffix = {
            "science": "primary research measurement",
            "web": "official primary source",
            "general": "official data definition",
        }[topic]
    neutral = neutral.strip()[:235]
    if len(neutral) < 2:
        return [], topic
    # Reuse a narrower hint only when its informative terms already occur in
    # the neutral query. Never reinsert the claim's removed date or value.
    neutral_words = set(neutral.casefold().split())
    hint_words = [word for word in re.findall(r"[^\W_]+", hint.casefold()) if word in neutral_words]
    secondary = " ".join(dict.fromkeys(hint_words)) if len(set(hint_words)) >= 3 else neutral
    return [neutral, f"{secondary[:235]} {suffix}"], topic


def contextual_plan(
    statement: str, hint: str, claim_type: str | None, preceding_question: str
) -> tuple[list[str], ResearchTopic, str | None]:
    queries, topic = research_plan(statement, hint, claim_type)
    if not REFERENCE.match(statement.strip()) or not preceding_question.rstrip().endswith("?"):
        return queries, topic, None
    names = []
    for match in NAMED_PHRASE.finditer(preceding_question[:420]):
        words = match[0].split()
        if match.start() == 0 and QUESTION_WORD.fullmatch(words[0]):
            words = words[1:]
        name = " ".join(words)
        if name and words[0][0].isupper() and not DATE.search(name):
            names.append(name)
    names = list(dict.fromkeys(names))
    # A single nearby name is a search cue. The original pronoun, quote and
    # working claim remain untouched, and the journalist sees the outgoing terms.
    if len(names) != 1 or names[0].casefold() in " ".join(queries).casefold():
        return queries, topic, None
    return [f"{names[0]} {query}"[:300] for query in queries], topic, names[0]
