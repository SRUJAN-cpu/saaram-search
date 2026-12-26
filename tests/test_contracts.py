import pytest
from pydantic import ValidationError

from app.contracts import (
    ErrorReply, FindReply, FindRequest, InspectReply, OpenReply, Result, Slice, Warning,
)

result = dict(url="https://example.org", title="", date=None, trust=1, why="x"*300)
item = dict(slice_id="a"*200, kind="chart", title="", tokens=0)
find = dict(contract="agent-search/1", query="", role=None, freshness=None)


def test_boundaries():
    assert FindRequest(**find).model_dump() == find
    assert len(FindReply(results=[result]*10).results) == 10
    assert len(InspectReply(outline=[item]*200, warnings=[]).outline) == 200
    assert Result(**(result | dict(date="2024-02-29"))).date == "2024-02-29"
    for code in ("login_required", "not_found", "outdated", "injection", "partial", "other"):
        Warning(code=code, detail="ಕ"*300)


@pytest.mark.parametrize("model,fields", [
    (FindRequest, {k:v for k,v in find.items() if k != "role"}),
    (FindRequest, {k:v for k,v in find.items() if k != "freshness"}),
    (FindRequest, find | dict(source=None)),
    (FindRequest, find | dict(account=None)),
    (FindRequest, find | dict(contract="agent-search/2")),
    (FindRequest, find | dict(freshness=dict(max_age_days=True))),
    (FindRequest, find | dict(freshness=dict(max_age_days=0))),
    (FindReply, dict(results=[result]*11)),
    (Result, {k:v for k,v in result.items() if k != "date"}),
    (Result, result | dict(url="file:///foo")),
    (Result, result | dict(date="2025-02-29")),
    (Result, result | dict(date="20251201")),
    (Result, result | dict(trust=1.1)),
    (Result, result | dict(trust=float("nan"))),
    (Result, result | dict(why="a"*301)),
    (Slice, item | dict(tokens=-1)),
    (Slice, item | dict(tokens="0")),
    (Slice, item | dict(kind="text")),
    (Slice, item | dict(slice_id="")),
    (Slice, item | dict(slice_id="a"*201)),
    (InspectReply, dict(outline=[item]*201, warnings=[])),
    (InspectReply, dict(outline=[])),
    (OpenReply, dict(slice_id="a", kind="section", content="", warnings=[])),
    (Warning, dict(code="other", detail="ಕ"*301)),
    (Warning, dict(code="unknown", detail="")),
    (ErrorReply, dict(error=dict(code="timeout", message=""))),
    (ErrorReply, dict(error=dict(code="internal", message="", trace=""))),
])
def test_rejected(model, fields):
    with pytest.raises(ValidationError):
        model(**fields)
