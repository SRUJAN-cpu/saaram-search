"""Keep complementary sources for questions that ask for several facts."""
import re

from app.context import focus

MULTI = re.compile(
    r"\b(?:and|both|compare|comparison|versus|vs|each|respectively|differences?|"
    r"between|across|separately|multiple|sources|also|then)\b|[;&]", re.I
)
CONNECTORS = set(focus.terms(
    "both compare comparison versus vs each respectively difference differences "
    "between across separately multiple sources also then"
))


def complements(query: str, texts: list[str], limit: int = 2) -> list[int]:
    """Keep the top hit. Fill gaps in its query coverage, breaking ties by rank."""
    if len(texts) < 2 or not MULTI.search(query):
        return []
    wanted = set(focus.terms(query)) - CONNECTORS
    if len(wanted) < 2:
        return []
    matches = [wanted.intersection(focus.terms(text[:12000])) for text in texts]
    missing = wanted - matches[0]
    picks = []
    while missing and len(picks) < limit:
        index = max(range(1, len(texts)), key=lambda i: len(matches[i] & missing))
        if not matches[index] & missing:
            break
        missing -= matches[index]
        picks.append(index)
    return picks
