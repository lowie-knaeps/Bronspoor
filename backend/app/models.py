import json
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    ValidationError,
    computed_field,
    field_validator,
)

ClaimType = Literal["statistical", "historical", "scientific", "other"]
ClaimStatus = Literal["open", "investigating", "reviewed", "dismissed"]
AnalysisProvider = Literal["ollama", "heuristic"]


def public_url(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        url = HttpUrl(str(HttpUrl(value)))
    except ValidationError:
        return None
    return str(url) if not (url.username or url.password) else None


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SegmentEdit(InputModel):
    text: str = Field(min_length=1, max_length=10000)


class ClaimSpan(InputModel):
    model_config = ConfigDict(str_strip_whitespace=False)

    segment_id: str
    start_char: int = Field(ge=0, strict=True)
    end_char: int = Field(gt=0, strict=True)
    quote: str = Field(min_length=1, max_length=10000)


class ClaimContext(InputModel):
    spans: list[ClaimSpan] = Field(min_length=1, max_length=10000)


class ClaimNarrativeEdit(InputModel):
    text: str = Field(min_length=1, max_length=10000)
    reason: str = Field(min_length=1, max_length=3000)
    notes: str = Field(max_length=10000)


class ClaimContentEdit(ClaimNarrativeEdit):
    query: str = Field(min_length=2, max_length=300)


class ClaimStatusEdit(InputModel):
    status: ClaimStatus


class ClaimEdit(ClaimContentEdit, ClaimStatusEdit):
    """The complete claim payload used by existing API clients."""


class SearchRequest(InputModel):
    query: str = Field(min_length=2, max_length=300)
    subject: str | None = Field(default=None, min_length=2, max_length=100)


class SourceEdit(InputModel):
    title: str = Field(min_length=1, max_length=1000)
    url: HttpUrl
    excerpt: str = Field(max_length=10000)
    notes: str = Field(max_length=10000)

    @field_validator("url")
    @classmethod
    def no_credentials(cls, value: HttpUrl) -> HttpUrl:
        if value.username or value.password:
            raise ValueError("Een bronlink mag geen inloggegevens bevatten.")
        return value


class Suggestion(ClaimContext):
    reason: str = Field(min_length=1, max_length=3000)
    query: str = Field(min_length=2, max_length=300)
    statement: str | None = None
    claim_type: ClaimType | None = None


class ModelSelection(InputModel):
    start_segment_number: int = Field(ge=1, strict=True)
    end_segment_number: int = Field(ge=1, strict=True)
    statement: str = Field(min_length=5, max_length=600)
    claim_type: ClaimType
    reason: str = Field(min_length=1, max_length=300)
    query: str = Field(min_length=2, max_length=300)


class Suggestions(InputModel):
    claims: list[ModelSelection] = Field(max_length=12)


class SegmentView(BaseModel):
    id: str
    recording_id: str
    start: float
    end: float
    text: str


class RelevanceSignal(BaseModel):
    kind: Literal["subject", "term", "relation"]
    field: Literal["title", "description"]
    match: str


class SourceRelevance(BaseModel):
    score: int
    signals: list[RelevanceSignal]


class SourceMetadata(BaseModel):
    doi: str | None = None
    year: int | None = None
    authors: list[str] = Field(default_factory=list)
    publication: str | None = None
    language: str | None = None
    description: str | None = None
    source_type: str | None = None
    organization: str | None = None
    original_url: HttpUrl | None = None
    search_url: HttpUrl | None = None
    title_terms: list[str] = Field(default_factory=list)
    abstract_terms: list[str] = Field(default_factory=list)
    relevance: SourceRelevance | None = None

    @field_validator("search_url", mode="before")
    @classmethod
    def legacy_search_url(cls, value: object) -> str | None:
        # Older imports did not validate the original provider link's length.
        return public_url(value)


class SourceView(BaseModel):
    id: str
    claim_id: str
    title: str
    url: str
    excerpt: str
    provider: str
    query: str
    retrieved_at: str
    notes: str
    provenance: str

    @computed_field
    @property
    def metadata(self) -> SourceMetadata:
        provenance = json.loads(self.provenance)
        metadata = provenance.get("metadata", {})
        return SourceMetadata.model_validate(
            {**metadata, "search_url": provenance.get("url") if self.query else None}
        )


class ClaimRecord(ClaimEdit):
    id: str
    recording_id: str
    segment_id: str
    start_char: int
    end_char: int
    quote: Annotated[str, StringConstraints(strip_whitespace=False)]
    spans: list[ClaimSpan]
    origin: Literal["manual", "heuristic", "ollama"]
    claim_type: ClaimType | None = None


class ClaimView(ClaimRecord):
    anchor_stale: bool
    sources: list[SourceView]


class RecordingSummary(BaseModel):
    id: str
    name: str
    status: Literal["queued", "transcribing", "ready", "failed"]
    error: str | None
    language: str | None
    duration: float | None
    created_at: str


class RecordingView(RecordingSummary):
    analysis_status: Literal["idle", "queued", "running", "completed", "failed"]
    analysis_provider: AnalysisProvider | None
    analysis_error: str | None
    segments: list[SegmentView]
    claims: list[ClaimView]


class HealthView(BaseModel):
    status: Literal["ok"]
    suggestion_provider: Literal["ollama", "heuristic"]
    ollama_model: str | None
    whisper_model: str
    research_supported: bool = True
    web_search_enabled: bool = False
    research_active: bool = False


class ProviderSearchStats(BaseModel):
    provider: Literal["Wikipedia", "Crossref"]
    query: str
    requested: int
    received: int | None
    relevant: int | None
    filtered: int | None
    error: str | None = None


class SearchResponse(BaseModel):
    sources: list[SourceView]
    warnings: list[str]
    found: int
    providers: list[ProviderSearchStats]
    new_source_ids: list[str]
