from datetime import date
from typing import Annotated, Literal

import httpx
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr, field_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False,
                              revalidate_instances="always", hide_input_in_errors=True)


class Account(Model):
    username: SecretStr
    password: SecretStr
    login_url: SecretStr
    cookie: SecretStr


class Request(Model):
    contract: Literal["agent-search/1"]
    account: Account | None = Field(default=None, repr=False, exclude_if=lambda v: v is None)

    @field_validator("account", "source", check_fields=False)
    @classmethod
    def object_if_present(cls, value):
        if value is None:
            raise ValueError("Expected an object")
        return value


class Freshness(Model):
    max_age_days: int = Field(gt=0)


class Source(Model):
    search_url: str


class FindRequest(Request):
    query: str
    role: str | None
    freshness: Freshness | None
    source: Source | None = Field(default=None, exclude_if=lambda v: v is None)


class InspectRequest(Request):
    url: str
    query: str


SliceId = Annotated[str, Field(min_length=1, max_length=200)]
Kind = Literal["section", "table", "chart"]


class OpenRequest(Request):
    url: str
    slice_id: SliceId


def calendar_day(value: str) -> str:
    date.fromisoformat(value)
    return value


Day = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"), AfterValidator(calendar_day)]


class Result(Model):
    url: str
    title: str
    date: Day | None
    trust: float = Field(ge=0, le=1)
    why: str = Field(max_length=300)

    @field_validator("url")
    @classmethod
    def http_url(cls, value: str) -> str:
        try:
            url = httpx.URL(value)
        except httpx.InvalidURL:
            raise ValueError("Invalid URL") from None
        if url.scheme not in ("http", "https") or not url.host or " " in url.host or "%" in url.host:
            raise ValueError("Expected HTTP(S)")
        return value


class FindReply(Model):
    results: list[Result] = Field(max_length=10)


class Warning(Model):
    code: Literal["login_required", "not_found", "outdated", "injection", "partial", "other"]
    detail: str = Field(max_length=300)


class Slice(Model):
    slice_id: SliceId
    kind: Kind
    title: str
    tokens: int = Field(ge=0)


class InspectReply(Model):
    outline: list[Slice] = Field(max_length=200)
    warnings: list[Warning]


class OpenReply(Model):
    slice_id: SliceId
    kind: Kind
    content: str
    date: Day | None
    warnings: list[Warning]


class Error(Model):
    code: Literal["unsupported", "blocked", "not_found", "internal"]
    message: str


class ErrorReply(Model):
    error: Error


def unsupported() -> ErrorReply:
    return ErrorReply(error=Error(code="unsupported", message="Operation unavailable"))
