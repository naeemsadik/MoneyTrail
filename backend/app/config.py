"""Settings, read once from the environment."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Connection:
    """One city we talk to: the Test Runner or the Evaluator."""
    name: str
    url: str
    key: str


def _connections() -> tuple[Connection, ...]:
    """Entries without a url or a key are switched off. They must never mean "allow"."""
    raw = json.loads(os.getenv("CITY_CONNECTIONS") or "[]")
    found = tuple(
        Connection(item["name"], item["url"].strip().rstrip("/"), item["key"].strip())
        for item in raw
        if item.get("url", "").strip() and item.get("key", "").strip()
    )
    if len({c.key for c in found}) != len(found) or len({c.name for c in found}) != len(found):
        raise ValueError("CITY_CONNECTIONS: every connection needs its own name and key")
    return found


def _required(name: str) -> str:
    """A setting we cannot start without: from the environment, or from the file that NAME_FILE points to."""
    file = Path(os.getenv(f"{name}_FILE") or "none")
    value = os.getenv(name) or (file.read_text().strip() if file.is_file() else "")
    if not value:
        raise RuntimeError(f"{name} is not set")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=lambda: _required("DATABASE_URL"), repr=False)
    privacy_secret: str = field(default_factory=lambda: _required("PRIVACY_SECRET"), repr=False)
    connections: tuple[Connection, ...] = field(default_factory=_connections, repr=False)
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""), repr=False)
    llm_fast: str = field(default_factory=lambda: os.getenv("LLM_FAST") or "gpt-5.4-mini")
    llm_strong: str = field(default_factory=lambda: os.getenv("LLM_STRONG") or "gpt-5.4-mini")
    cookie_secure: bool = field(default_factory=lambda: os.getenv("COOKIE_SECURE", "true").lower() != "false")

    def connection(self, name: str) -> Connection | None:
        return next((c for c in self.connections if c.name == name), None)


settings = Settings()
