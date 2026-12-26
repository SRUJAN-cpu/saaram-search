"""Real browser, offline web. Skipped where Playwright or its browser is not installed."""
import asyncio
import json
import socket
import threading

import pytest

from app.context import fetch, render
from app.context.fetch import Page
from app.core import deadline
from tests.context.conftest import served
from tests.context.test_context import SITE, codes, inspect, open_

pytest.importorskip("playwright")


@pytest.fixture(scope="module", autouse=True)
def browser():
    async def start():
        deadline.current.set(deadline.Deadline.start())
        await render.render(Page(SITE, 200, "text/html", "<p>x", False))
    try:
        asyncio.run(start())
    except render.Unavailable:
        pytest.skip("No browser. Run: python -m playwright install chromium")


def script(code, body="<div id=root></div>"):
    return f"<!doctype html><title>App</title><body>{body}<script>{code}</script>"


def everything(reply, url=SITE):
    return "\n".join(open_(s["slice_id"], url)["content"] for s in reply["outline"])


def test_dynamic_forum(web, monkeypatch):
    monkeypatch.setattr("app.context.focus.MERGED_TOKENS", 0)
    web[SITE] = script("""
      fetch('/api/threads').then(r => r.json()).then(all => {
        root.innerHTML = all.map(t => `<h2>${t.title}</h2><p>${t.text}</p>`).join('');
        return fetch('/api/more', {method: 'POST', body: '{}',
                                   headers: {'content-type': 'application/json'}});
      }).then(r => r.text()).then(t => { root.innerHTML += `<h2>Reply</h2><p>${t}</p>` })""")
    web[SITE + "api/threads"] = served(json.dumps(
        [dict(title="Warp tension", text="Loosen the beam first.")]).encode(), "application/json")
    web[SITE + "api/more"] = served(b"Worked for me.", "text/plain")
    reply = inspect(query="beam")
    assert [s["title"] for s in reply["outline"]] == ["Warp tension", "Reply"]
    assert reply["warnings"] == []
    assert "Worked for me." in everything(reply)
    assert [request.method for _, request in web["seen"]] == ["GET", "GET", "POST"]


def test_plain_page_never_starts_browser(web, monkeypatch):
    async def fail(page, session=None):
        raise AssertionError
    monkeypatch.setattr(render, "render", fail)
    web[SITE] = "<p>Short but complete.</p>"
    assert inspect()["warnings"] == []


def test_page_cannot_reach_private_network_or_post_elsewhere(web):
    hits = []
    canary = socket.create_server(("127.0.0.1", 0))
    port = canary.getsockname()[1]

    def listen():
        while True:
            try:
                connection, _ = canary.accept()
            except OSError:
                return
            hits.append(1)
            connection.close()
    threading.Thread(target=listen, daemon=True).start()
    web["https://other.example/log"] = served(b"stolen", "text/plain")
    web[SITE] = script(f"""
      const local = '127.0.0.1:{port}';
      const tries = [
        () => fetch('http://' + local + '/f', {{mode: 'no-cors'}}),
        () => fetch('http://localhost:{port}/f', {{mode: 'no-cors'}}),
        () => fetch('https://inside.example/f', {{mode: 'no-cors'}}),
        () => fetch('https://other.example/log', {{method: 'POST', mode: 'no-cors', body: 'x'}}),
        () => navigator.sendBeacon('http://' + local + '/b', 'x'),
        () => new WebSocket('ws://' + local),
        () => new EventSource('http://' + local + '/e'),
        () => {{ new Image().src = 'http://' + local + '/i' }},
        () => {{ const f = document.createElement('iframe'); f.src = 'http://' + local;
                 document.body.append(f) }},
        () => window.open('http://' + local + '/w'),
        () => new Worker(URL.createObjectURL(new Blob([`fetch('http://${{local}}/k')`]))),
        () => new RTCPeerConnection({{iceServers: [{{urls: 'stun:' + local}}]}}),
      ];
      Promise.allSettled(tries.map(async f => f())).then(all => {{
        root.innerHTML = '<p>' + all.map(r => r.status).join(' ') + ' finished</p>' }})""")
    try:
        text = everything(inspect())
    finally:
        canary.close()
    assert "finished" in text
    assert text.split()[:4] == ["rejected"] * 4  # the four fetches
    assert text.split()[11] == "rejected"        # WebRTC
    assert hits == []
    assert {url for url, _ in web["seen"]} == {SITE}


def test_chart_values_are_recovered(web):
    web[SITE] = script("""
      window.Chart = {instances: {0: {canvas: document.querySelector('canvas'),
        options: {plugins: {title: {text: 'Yarn sold'}}},
        data: {labels: ['Jan', 'Feb'], datasets: [{label: 'Kg', data: [12.5, 9]}]}}}}""",
                       "<h1>Report</h1><canvas></canvas>")
    chart = next(s for s in inspect()["outline"] if s["kind"] == "chart")
    opened = open_(chart["slice_id"])
    assert opened["content"].split("\n") == [
        "|  | Kg |", "| --- | --- |", "| Jan | 12.5 |", "| Feb | 9 |"]
    assert chart["title"] == "Yarn sold" and opened["warnings"] == []


SCROLL = """let page = 0, busy = false;
  const more = async () => { if (busy || page >= LAST) return; busy = true;
    const t = await (await fetch('/api?page=' + ++page)).text();
    root.insertAdjacentHTML('beforeend', `<p style="height:900px">${t}</p>`); busy = false };
  addEventListener('scroll', more); more();"""


def slow_pages(web, monkeypatch, delay):
    plain = fetch.new_client

    def client():
        made = plain()
        send = made.send

        async def late(request, **options):
            if request.url.path == "/api":
                await asyncio.sleep(delay)
            return await send(request, **options)
        made.send = late
        return made
    monkeypatch.setattr(fetch, "new_client", client)
    for number in range(1, 400):
        web[f"{SITE}api?page={number}"] = served(f"Reply {number}.".encode(), "text/plain")


def test_infinite_scroll_loads_every_reply(web, monkeypatch):
    slow_pages(web, monkeypatch, 0.45)
    web[SITE] = script(SCROLL.replace("LAST", "6"))
    reply = inspect()
    text = everything(reply)
    assert all(f"Reply {n}." in text for n in range(1, 7)) and reply["warnings"] == []


def test_unfinished_scroll_is_admitted(web, monkeypatch):
    monkeypatch.setattr(render, "MAX_SECONDS", 4.0)
    slow_pages(web, monkeypatch, 0.2)
    web[SITE] = script(SCROLL.replace("LAST", "399"))
    reply = inspect()
    assert "Reply 1." in everything(reply) and "partial" in codes(reply)


def test_endless_page_returns_in_time(web, monkeypatch):
    monkeypatch.setattr(render, "MAX_SECONDS", 4.0)
    web[SITE] = script("root.innerHTML = '<p>Ready text</p>'; setInterval(() => fetch('/p'), 50)")
    assert "Ready text" in everything(inspect())
    web[SITE + "spin"] = script("while (true) {}")
    assert codes(inspect(SITE + "spin")) == ["partial"]
    assert len(web["seen"]) < render.MAX_REQUESTS + 10


def test_sparse_chart_series_keep_their_own_categories(web):
    web[SITE] = script("""
      window.Highcharts = {charts: [{renderTo: root, title: {textStr: 'Meter readings'},
        series: [
          {visible: true, name: 'East (kW)', data: [{category:'May', y:0}, {category:'June', y:9}]},
          {visible: true, name: 'West (kW)', data: [{category:'June', y:-3.25}]}
        ]}]};
    """)
    item = next(s for s in inspect()["outline"] if s["kind"] == "chart")
    content = open_(item["slice_id"])["content"]
    assert "|  | East (kW) | West (kW) |" in content
    assert "| May | 0 |  |" in content
    assert "| June | 9 | -3.25 |" in content


def test_timeout_after_dynamic_content_keeps_captured_text(web, monkeypatch):
    async def interrupted(tab, gate, seconds):
        await tab.evaluate("root.innerHTML = '<p>First visible reply.</p>'")
        raise TimeoutError

    monkeypatch.setattr(render, "settle", interrupted)
    web[SITE] = script("root.textContent = 'Starting'")
    reply = inspect()
    assert "First visible reply." in everything(reply)
    assert "partial" in codes(reply)
