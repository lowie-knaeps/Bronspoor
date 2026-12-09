import math
import os
from dataclasses import dataclass, field
from pathlib import Path


def positive_seconds(name: str, default: float) -> float:
    value = float(os.getenv(name, str(default)))
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive, finite number")
    return value


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(
        default_factory=lambda: Path(os.getenv("DATA_DIR", Path(__file__).resolve().parents[1] / "data"))
    )
    whisper_model: str = field(default_factory=lambda: os.getenv("WHISPER_MODEL", "base"))
    whisper_language: str | None = field(
        default_factory=lambda: os.getenv("WHISPER_LANGUAGE", "").strip().lower() or None
    )
    ollama_url: str = field(default_factory=lambda: os.getenv("OLLAMA_URL", "http://127.0.0.1:11434"))
    ollama_model: str = field(default_factory=lambda: os.getenv("OLLAMA_MODEL", ""))
    ollama_timeout: float = field(default_factory=lambda: positive_seconds("OLLAMA_TIMEOUT_SECONDS", 300))
    web_search_url: str = field(default_factory=lambda: os.getenv("SEARXNG_URL", "").strip())
    research_run_consent: bool = field(default_factory=lambda: os.getenv("RESEARCH_RUN_CONSENT", "1") == "1")
    research_hosts: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            host.strip().lower()
            for host in os.getenv(
                "RESEARCH_PAGE_HOSTS", "newsroom.spotify.com,www.nature.com,pmc.ncbi.nlm.nih.gov"
            ).split(",")
            if host.strip()
        )
    )
    research_search_timeout: float = field(
        default_factory=lambda: positive_seconds("RESEARCH_SEARCH_TIMEOUT_SECONDS", 12)
    )
    research_page_timeout: float = field(
        default_factory=lambda: positive_seconds("RESEARCH_PAGE_TIMEOUT_SECONDS", 10)
    )
    research_deadline: float | None = field(
        default_factory=lambda: (
            positive_seconds("RESEARCH_DEADLINE_SECONDS", 340)
            if os.getenv("RESEARCH_DEADLINE_SECONDS")
            else None
        )
    )
    source_contact: str = field(default_factory=lambda: os.getenv("SOURCE_CONTACT", ""))
    max_upload_bytes: int = 100 * 1024 * 1024
    max_duration_seconds: int = 30 * 60
