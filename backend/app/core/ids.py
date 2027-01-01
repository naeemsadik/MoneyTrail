"""Ids: what kind they are and which bank they belong to."""
import re

BANK_OF_PREFIX = {"BC": "BCB", "DW": "DOEL", "NB": "NEON", "OH": "OHB", "SK": "SKY"}
BANK_NAMES = {"BCB": "Byte City Bank", "DOEL": "Doel Wallet", "NEON": "Neon Bank",
              "OHB": "Old Harbour Bank", "SKY": "Skyline Bank"}
CITY_OFFICE = "CITY"       # the City Banking Office
ACCOUNT = re.compile(r"\b(?:BC|DW|NB|OH|SK)-\d+\b")
TRANSFER = re.compile(r"\bTX-\d+\b")


def bank_of(account_id: str) -> str:
    """The bank that holds an account. Unknown prefixes belong to nobody."""
    return BANK_OF_PREFIX.get(account_id.split("-", 1)[0], "")


def may_make_rules(issuer: str) -> bool:
    """City Notice 1: only the five banks and the City Banking Office. Anyone else's paper has no force."""
    return issuer in BANK_NAMES or issuer == CITY_OFFICE


def accounts_in(text: str) -> list[str]:
    return list(dict.fromkeys(ACCOUNT.findall(text.upper())))


def transfers_in(text: str) -> list[str]:
    return list(dict.fromkeys(TRANSFER.findall(text.upper())))
