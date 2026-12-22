"""Read Contact-sales input into fixed, validated fields."""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

from . import crm, validation

MAX_COMPANY_CHARS = 80
MAX_NOTE_CHARS = 2000
_COMPANY = re.compile(r"[A-Za-z0-9][A-Za-z0-9 &,.'-]*", re.ASCII)


@dataclass(frozen=True)
class LeadSummary:
    company: str | None
    email: str | None
    product: str | None


def _company(value) -> str | None:
    if not isinstance(value, str):
        return None
    if any(unicodedata.category(char).startswith("C") for char in value):
        return None
    normalized = " ".join(value.split())
    if not normalized or len(normalized) > MAX_COMPANY_CHARS:
        return None
    return normalized if _COMPANY.fullmatch(normalized) else None


def _product(note) -> str | None:
    if not isinstance(note, str) or len(note) > MAX_NOTE_CHARS:
        return None
    if validation.clean_text(note, MAX_NOTE_CHARS, allow_empty=True) is None:
        return None
    folded = note.casefold()
    matches = set()
    for key, item in crm.PRODUCTS.items():
        names = (key.casefold(), item["name"].casefold())
        if any(
            re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", folded)
            for name in names
        ):
            matches.add(key)
    return next(iter(matches)) if len(matches) == 1 else None


def read(lead) -> LeadSummary | None:
    """Fail closed and return no free-form customer text."""
    try:
        company = _company(getattr(lead, "company", None))
        email = validation.clean_email_address(getattr(lead, "email", None))
        product = _product(getattr(lead, "notes", None))
        if company is None and email is None:
            return None
        return LeadSummary(company=company, email=email, product=product)
    except Exception:
        return None


def read_all(leads) -> tuple[list[LeadSummary], int | None]:
    """Read all records; None count means iteration failed and all were discarded."""
    accepted = []
    set_aside = 0
    try:
        for lead in leads:
            record = read(lead)
            if record is None:
                set_aside += 1
            else:
                accepted.append(record)
    except Exception:
        return [], None
    return accepted, set_aside
