"""Derive discovery text and lexical role evidence without mutating FindRequest."""
import unicodedata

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
    return f"{request.query} {role}" if role else request.query


def coverage(terms: set[str], text: str | None) -> float:
    if not terms or not text:
        return 0.0
    return len(terms.intersection(_words(text))) / len(terms)
