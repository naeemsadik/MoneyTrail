"""Phone numbers never reach the database, a prompt, a log or a page.

A phone becomes `[phone:ab12]`: a short keyed hash, so two equal numbers still look equal.
One-time codes get the same treatment, so they can be compared without being kept.
"""
import hashlib
import hmac
import logging
import re
from collections import deque
from typing import Any

from app.config import settings

# Bangla digits map one to one onto ASCII digits, so positions in the text do not move.
_BANGLA = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_GAP = r"[\s\-.()]{0,2}"
PHONE = re.compile(
    r"(?<![0-9A-Za-z])"
    r"(?:(?:\+|00)?88" + _GAP + r")?"
    r"(?:"
    r"0" + _GAP + r"1" + _GAP + r"[3-9Xx](?:" + _GAP + r"[0-9Xx]){8}"  # any grouping
    r"|01[0-9Xx]{9}"                                                    # written in one piece
    r"|01[0-9Xx]{3}[\s\-][0-9Xx]{6}"                                    # 01XXX-110234
    r")(?![0-9A-Za-z])"
)
_PHONE_FIELDS = {"phone", "token"}


def _digest(kind: str, value: str, length: int) -> str:
    key = settings.privacy_secret.encode()
    return hmac.new(key, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()[:length]


def keyed_hash(raw: str) -> str:
    """Identifies a payload without letting anyone guess what was in it."""
    return _digest("payload", raw, 64)


def code_hash(code: str) -> str:
    return _digest("code", code.translate(_BANGLA).strip(), 32)


def codes_in(text: str) -> set[str]:
    """Hashes of every number in the text that could be a one-time code."""
    return {code_hash(c) for c in re.findall(r"(?<!\d)\d{4,8}(?!\d)", text.translate(_BANGLA))}


def _mask(match: re.Match) -> str:
    digits = re.sub(r"[^0-9X]", "", match.group(0).upper())[-11:]
    return f"[phone:{_digest('phone', digits, 4)}]"


def redact_text(text: str) -> str:
    plain = text.translate(_BANGLA)
    parts, end = [], 0
    for match in PHONE.finditer(plain):
        parts += [text[end:match.start()], _mask(match)]
        end = match.end()
    return "".join(parts) + text[end:]


def redact(value: Any) -> Any:
    """Clean a whole JSON value. Phone and token fields are dropped, codes become hashes."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        clean = {k: redact(v) for k, v in value.items() if k not in _PHONE_FIELDS}
        if "phone" in value and "code" in value:  # the result of SEND_CODE
            clean["code"] = None
            clean["code_hash"] = code_hash(str(value["code"]))
        return clean
    return value


class RedactingFormatter(logging.Formatter):
    """The last line of defence: every log line passes here, tracebacks included."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


KEPT_LOG: deque[str] = deque(maxlen=20_000)   # our last log lines, exactly as written: the admin can have them searched


class KeepingHandler(logging.StreamHandler):
    def emit(self, record: logging.LogRecord) -> None:
        KEPT_LOG.append(self.format(record))
        super().emit(record)


def setup_logging() -> None:
    handler = KeepingHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    for name in ("httpx", "httpx2", "httpcore", "openai", "langchain", "langgraph", "psycopg"):
        logging.getLogger(name).setLevel(logging.WARNING)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
