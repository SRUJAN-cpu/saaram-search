"""Explicit calendar evidence. Document metadata never supplies a commencement date."""
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone

from app.context.slicing import MONTH, written_day

DAY = (rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}} (?:{MONTH})\.?,? \d{{4}}|"
       rf"(?:{MONTH})\.? \d{{1,2}},? \d{{4}})\b")
AS_OF = re.compile(rf"\bas[- ]of\s*:?\s*({DAY})", re.I)
EVENT = re.compile(
    r"\b(?P<label>effective(?: date)?|takes? effect|in force|valid|applies|"
    r"amended|amendment date|suspended|suspension|reinstated|resumed|"
    r"superseded|replaced|repealed|revoked|withdrawn|expires?|expired|ends?)\b"
    r"(?: by (?:version |v)?[\w.-]+)?(?: (?P<link>on|from|as of|since|starting|effective|until|through))?"
    rf"\s*[:,-]?\s*(?P<day>{DAY})(?:\s+(?P<end>until|to|through)\s+(?P<finish>{DAY}))?", re.I)
CURRENT_STATUS = re.compile(
    r"\b(?:is |has been |now |currently |^)(?:now |currently )?"
    r"(?P<state>superseded|replaced|suspended|repealed|withdrawn|revoked)\b"
    r"|\b(?P<obsolete>no longer in (?:force|effect)|superseded by)\b", re.I | re.M)
HISTORY = re.compile(r"\b(?:as[- ]of|historical|archived|previous|formerly|original|before|version \d+|v\d+)\b", re.I)


VERSION = re.compile(r"\b(?:version\s+|v)(\d+(?:\.\d+)*)\b", re.I)


def version_match(query: str, title: str) -> int:
    """Compare explicit identifiers, never the numbers in dates or prices."""
    requested = set(VERSION.findall(query))
    listed = set(VERSION.findall(title)) if requested else set()
    if not listed:
        return 0
    return 1 if requested & listed else -1


def cutoff(query: str, today: date | None = None) -> str | None:
    """ISO days sort chronologically. Leave incomplete historical requests unresolved."""
    if match := AS_OF.search(query):
        return written_day(match[1])
    today = today or datetime.now(timezone.utc).date()
    if HISTORY.search(query) or any(int(y) < today.year for y in re.findall(r"\b(?:19|20)\d\d\b", query)):
        return None
    return today.isoformat()


@dataclass(frozen=True)
class Timing:
    reason: str = ""
    start: str | None = None
    excluded: bool = False

    @property
    def score(self) -> float:
        return -.85 if self.excluded else .25 if self.start else 0.0


def timing(text: str, target: str | None, published: str | None = None) -> Timing:
    """Assess one version. Suspension ranges are [from, until), 'through' includes the end."""
    if not target:
        return Timing()
    # A present-tense notice says nothing about the date of the change.
    # Dated transitions below take precedence over this fallback.
    notice = CURRENT_STATUS.search(text)
    if notice and target == datetime.now(timezone.utc).date().isoformat():
        state = notice["state"] or notice["obsolete"]
        if not EVENT.match(text, notice.end() - len(state)):
            return Timing(state.lower().removesuffix(" by"), excluded=True)
    starts, amendments, stops, resumes = [], [], [], []
    for match in EVENT.finditer(text):
        prefix = text[max(0, match.start() - 16):match.start()].lower()
        if re.search(r"\b(?:not|never|proposed|draft)\s*$", prefix):
            continue
        day = written_day(match["day"])
        if not day:
            continue
        label = match["label"].lower()
        end = written_day(match["finish"]) if match["finish"] else None
        link = (match["link"] or "").lower()
        if link in ("until", "through"):
            if label.startswith("suspend"):
                if target < day or target == day and link == "through":
                    return Timing(f"suspended {link} {day}", excluded=True)
            else:
                stops.append((day, "ended", None, link))
            continue
        if label in ("amended", "amendment date"):
            amendments.append(day)
        elif label in ("resumed", "reinstated"):
            resumes.append(day)
        elif label.startswith("suspend") or label == "suspension":
            stops.append((day, "suspended", end, match["end"]))
        elif label.startswith(("supersed", "replac", "repeal", "revok", "withdraw", "expir", "end")):
            stops.append((day, label, None, None))
        else:
            starts.append(day)
            if end:
                stops.append((end, "ended", None, match["end"]))

    for day, label, end, boundary in sorted(stops, key=lambda stop: stop[0], reverse=True):
        inclusive = (boundary or "").lower() == "through"
        if day > target or (label == "ended" and inclusive and day == target):
            continue
        if label == "suspended":
            if end and (target > end or target == end and not inclusive):
                continue
            if any(day < resume <= target for resume in resumes):
                continue
        return Timing(f"{label} {day}", excluded=True)
    if starts:
        active = [d for d in starts if d <= target]
        if not active:
            return Timing(f"effective later {min(starts)}", excluded=True)
        day = max(active)
        return Timing(f"effective {day}", day)
    if published and published > target:
        return Timing(f"published later {published}", excluded=True)
    # Editing a text does not establish when its provisions enter force.
    if amendments:
        return Timing(f"amended {max(amendments)}")
    return Timing()
