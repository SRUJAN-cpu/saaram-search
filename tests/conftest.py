import httpx
import pytest


@pytest.fixture
def corpus():
    return {
        "http://127.0.0.1:9876/loom": "<h1>Moonloom</h1><p>Indigo thread inventory.</p>",
        "http://127.0.0.1:9876/kite": "<h1>Skyfold</h1><p>Paper kite workshop.</p>",
    }


@pytest.fixture
def fictional_search(corpus):
    def search(term):
        return [url for url, body in corpus.items() if term.casefold() in body.casefold()]
    return search


@pytest.fixture
def local_transport(corpus):
    # Explicit test-only allowance. No socket, DNS override or production flag.
    def respond(request):
        if request.method != "GET" or str(request.url) not in corpus:
            raise ValueError("Unknown fixture")
        return httpx.Response(200, text=corpus[str(request.url)])
    return httpx.MockTransport(respond)
