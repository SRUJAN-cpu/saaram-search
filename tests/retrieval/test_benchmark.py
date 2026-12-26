"""Exercise the seeded path with synthetic sites and no external network."""
import json
from urllib.parse import parse_qs

import pytest

from app.context import account
from app.retrieval import service
from tests.context.conftest import served, web
from tests.context.test_context import ARTICLE, call, inspect, open_

HOST = "https://fabric-123.sites.hack.produck.dev"
SEARCH = HOST + "/directory?edition=4"


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("Seeded requests must never contact Tavily")

    monkeypatch.setattr(service.discovery.public, "search", forbidden)
    monkeypatch.setattr(account, "sessions", account.Sessions())


def find(query="cotton threads red", url=SEARCH, **extra):
    return call(("/find", dict(query=query, source={"search_url": url},
                               role=None, freshness=None) | extra))[0]


def test_form_to_inspect_to_open(web):
    web[SEARCH] = """<form method="get" action="/lookup" role="search">
      <input type=hidden name=edition value=4><input name=words></form>"""
    target = HOST + "/lookup?edition=4&words=cotton+threads+red"
    web[target] = """<nav><a href="/">Home</a></nav>
      <main><article><a href="/yarn">Yarn</a></article>
      <article><a href="/guide">Threads</a><p>Red cotton</p></article></main>"""
    web[HOST + "/guide"] = ARTICLE
    result = find()
    assert HOST.removeprefix("https://") in result["results"][0]["why"]
    url = result["results"][0]["url"]
    assert url == HOST + "/guide"
    first = inspect(url, "cotton threads red")["outline"][0]
    opened = open_(first["slice_id"], url)
    assert opened["slice_id"] == first["slice_id"]
    assert opened["kind"] == first["kind"]
    assert "Use cotton." in opened["content"]
    # The results are read once, by /find; /inspect and /open reuse that.
    assert [u for u, _ in web["seen"]] == [SEARCH, target, url, HOST + "/yarn"]


def test_post_declared_search_only(web):
    web[SEARCH] = """<form method=post action=/lookup>
        <input type=search name=phrase><input type=hidden name=scope value=all></form>"""
    web[HOST + "/lookup"] = "<a href='/file'>Weaving</a>"
    assert find("ಸಾರ & cotton", role="weaver")["results"][0]["url"] == HOST + "/file"
    req = web["seen"][1][1]
    assert req.method == "POST"
    assert parse_qs(req.content.decode()) == {"phrase": ["ಸಾರ & cotton weaver"], "scope": ["all"]}


def test_supplied_url_and_same_origin_only(web):
    web[SEARCH] = served(json.dumps({"results": [
        {"url": "/doc", "title": "Threads"}, {"url": "https://evil.example/leak"},
        {"url": "//other-99.sites.hack.produck.dev/leak"},
    ]}).encode(), "application/json")
    reply = find()
    assert [item["url"] for item in reply["results"]] == [HOST + "/doc"]
    assert [u for u, _ in web["seen"]] == [SEARCH, HOST + "/doc"]


def test_no_invented_search_field(web):
    web[SEARCH] = '<form method=post action="/subscribe"><input name=email></form>'
    assert find() == {"results": []}
    assert [u for u, _ in web["seen"]] == [SEARCH]


@pytest.mark.parametrize("url", ["https://public.example/", "http://127.0.0.1/",
                                 "https://nosuffix.sites.hack.produck.dev/", HOST + ".evil.example/", HOST.replace("https", "http")])
def test_site_scope(web, url):
    assert find(url=url)["error"]["code"] == "blocked"
    assert not web["seen"]


@pytest.mark.parametrize("page", [
    served(status=302, location="https://evil.example/"),
    '<form method=get action="//evil.example/"><input type=search name=term></form>',
])
def test_never_send_query_off_site(web, page):
    web[SEARCH] = page
    assert find()["error"]["code"] == "blocked"
    assert len(web["seen"]) == 1


def test_account_isolation(web, caplog):
    web[HOST + "/login"] = "Already signed in"
    web[SEARCH] = '<a href="/doc">Cotton</a>'
    credentials = dict(username="user", password="pw-marker", cookie="sid=cookie-marker",
                       login_url=HOST + "/login")
    reply = find(account=credentials)
    assert reply["results"]
    sent = {url: request.headers.get("cookie") for url, request in web["seen"]}
    assert sent[SEARCH] == "sid=cookie-marker"
    assert sent[HOST + "/doc"] is None  # checking a result never uses the account
    assert "marker" not in caplog.text + str(reply)
    find()
    assert "cookie" not in web["seen"][-1][1].headers


def json_page(value):
    return served(json.dumps(value).encode(), "application/json")


@pytest.mark.parametrize("method", ["get", "post"])
def test_explicit_openapi_search(web, method):
    text = {"type": "string"}
    if method == "get":
        operation = {"parameters": [{"in": "query", "name": "needle", "schema": text}]}
    else:
        schema = {"type": "object", "properties": {"userInput": text}}
        operation = {"requestBody": {"content": {"application/json": {"schema": schema}}}}
    operation["operationId"] = "search"
    operation["responses"] = {"200": {"description": "Results"}}
    web[SEARCH] = json_page({"openapi": "3.1.0", "info": {"title": "Fixture", "version": "1"},
                             "paths": {"/catalogue": {method: operation}}})
    target = HOST + "/catalogue" + ("?needle=red+%26+blue" if method == "get" else "")
    web[target] = json_page({"results": [{"title": "Blue cotton", "url": "/guide"}]})
    assert find("red & blue")["results"][0]["url"] == HOST + "/guide"
    assert [u for u, _ in web["seen"]] == [SEARCH, target, HOST + "/guide"]
    req = web["seen"][1][1]
    assert req.method == method.upper()
    if method == "post":
        assert req.headers["content-type"] == "application/json"
        assert json.loads(req.content) == {"userInput": "red & blue"}


@pytest.mark.parametrize("page", [
    '<form action="/unconfirmed" method=delete><input type=search name=term></form>',
    '<form action="/unconfirmed" method=post><input type=search name=a><input type=search name=b></form>',
])
def test_missing_or_ambiguous_form_controls(web, page):
    web[SEARCH] = page
    find()
    assert [u for u, _ in web["seen"]] == [SEARCH]


@pytest.mark.parametrize("document", [
    {"method": "POST", "action": "/unconfirmed"},
    {"openapi": "3.1.0", "paths": {"/unconfirmed": {"post": {"operationId": "delete"}}}},
    {"openapi": "3.1.0", "paths": {"/unconfirmed": {"get": {"operationId": "search"}}}},
])
def test_never_probe_undocumented_json(web, document):
    web[SEARCH] = json_page(document)
    assert find()["error"]["code"] == "internal"
    assert [u for u, _ in web["seen"]] == [SEARCH]


def test_form_without_method_is_get(web):
    web[SEARCH] = '<form action="/lookup"><input type=search name=q></form>'
    web[HOST + "/lookup?q=yarn"] = "<ol><li><a href='/doc'>Yarn</a></li></ol>"
    assert find("yarn")["results"][0]["url"] == HOST + "/doc"


def test_results_on_sister_sites_of_the_same_run(web):
    shop, other = HOST.replace("fabric", "shop"), HOST.replace("123", "999")
    web[SEARCH] = f"""<ol><li><a href="{shop}/doc">Yarn</a>
        <time datetime="2024-02-22">22 February 2024</time><p>Red</p></li>
        <li><a href="{other}/leak">Yarn</a></li><li><a href="https://evil.example/">Yarn</a></li>
        <li><a href="http://shop-123.sites.hack.produck.dev/plain">Yarn</a></li></ol>"""
    results = find("yarn")["results"]
    assert [(r["url"], r["date"]) for r in results] == [(shop + "/doc", "2024-02-22")]
