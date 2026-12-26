"""Deterministic deadline and fallback coverage without a browser."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app.context import render
from tests.context.test_context import SITE, codes, inspect, open_


def test_deadline_before_first_scroll_is_incomplete():
    tab = AsyncMock()
    tab.evaluate.return_value = 12
    assert asyncio.run(render.settle(tab, AsyncMock(), 0)) is True


@pytest.mark.parametrize("mode", ["unchanged", "unavailable", "more"])
def test_partial_warning_survives_snapshot_choice(web, monkeypatch, mode):
    static = "<p>" + "Available before rendering. " * 12 + "</p>"
    web[SITE] = static + "<script>fetch('/more')</script>"

    async def interrupted(page, session):
        if mode == "unavailable":
            raise render.Unavailable("Browser interrupted.")
        extra = "<p>First dynamic reply.</p>" if mode == "more" else ""
        return static + extra, page.url, True

    monkeypatch.setattr(render, "render", interrupted)
    result = inspect()
    opened = open_(result["outline"][0]["slice_id"])
    assert "Available before rendering." in opened["content"]
    if mode == "more":
        assert "First dynamic reply." in opened["content"]
    assert codes(result) == codes(opened) == ["partial"]
