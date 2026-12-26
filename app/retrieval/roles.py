"""Derive discovery text and lexical role evidence without mutating FindRequest."""
import re
import unicodedata

from app.context.focus import FILLER
from app.contracts import FindRequest


def _words(text: str):
    # Keep combining marks with their letters, including in Indic scripts.
    word = []
    for char in unicodedata.normalize("NFKC", text):
        if char.isalnum() or (word and unicodedata.category(char).startswith("M")):
            word.append(char)
        elif word:
            yield "".join(word).casefold()
            word.clear()
    if word:
        yield "".join(word).casefold()


def role_terms(role: str | None) -> set[str]:
    return set(_words(role or ""))


def discovery_query(request: FindRequest) -> str:
    role = " ".join((request.role or "").split())
    if not role:
        return request.query
    side = concern(role)
    # "launch review" says why somebody asks, and only finds software review sites.
    subject = " ".join(FILLER.sub(" ", request.query).split()) if side else ""
    return f"{subject or request.query} {f'{side} official documentation' if side else role}"


# A department asks for its own side of a subject, which rarely uses the department's name.
CONCERNS = {"finance": "pricing cost", "accounting": "pricing billing", "procurement": "pricing contract terms",
            "engineering": "technical limits", "security": "security model isolation",
            "legal": "terms compliance", "support": "troubleshooting help"}


def concern(role: str) -> str | None:
    return CONCERNS.get(role.casefold())


def coverage(terms: set[str], text: str | None) -> float:
    if not terms or not text:
        return 0.0
    return len(terms.intersection(_words(text))) / len(terms)
