"""The API key stays out of the urllib3 debug log and out of error texts."""
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

from pytmdb import TMDBClient
from pytmdb.harvest.tmdb_movies import TMDBMoviesSource
from pytmdb.transport import make_cf_session, make_session

KEY = "0123456789abcdef0123456789abcdef"  # a dummy v3 key
TOKEN = "eyJkdW1teSI6MX0.eyJkdW1teSI6Mn0.ZHVtbXk"  # a dummy v4 token
POOL = logging.getLogger("urllib3.connectionpool")


@pytest.fixture
def server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            body = json.dumps({"results": [], "total_pages": 1}).encode()
            self.send_response(401 if self.path.startswith("/denied") else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", seen
    httpd.shutdown()


def test_the_debug_log_holds_no_key(server, caplog):
    url, _ = server
    caplog.set_level(logging.DEBUG)
    make_session().get(f"{url}/3", params={"query": "x", "api_key": KEY})
    assert "api_key=***" in caplog.text and KEY not in caplog.text


def test_a_client_hides_its_key_and_changes_no_other_line(caplog):
    caplog.set_level(logging.DEBUG)
    TMDBClient(api_key=KEY)
    TMDBClient(api_key=KEY)
    POOL.debug('"GET %s"', f"/3?query=x&api_key={KEY}")
    POOL.debug('"GET %s"', "/other?api_key=not-ours&page=2")
    assert caplog.messages == ['"GET /3?query=x&api_key=***"',
                               '"GET /other?api_key=not-ours&page=2"']
    assert len(POOL.filters) == 1


def test_the_error_of_a_stealth_session_holds_no_key(server):
    url, _ = server
    response = make_cf_session().get(f"{url}/denied", params={"api_key": KEY})
    with pytest.raises(requests.HTTPError) as caught:
        response.raise_for_status()
    assert "api_key=***" in str(caught.value) and KEY not in str(caught.value)


def test_a_v4_token_goes_only_in_the_header(server, monkeypatch):
    url, seen = server
    monkeypatch.setattr(TMDBClient, "BASE", url)
    TMDBClient(api_key=TOKEN).search_movie("x")
    monkeypatch.setenv("TMDB_API_KEY", TOKEN)
    source = TMDBMoviesSource(delay=0)
    source.base = f"{url}/discover"
    source.fetch(source.initial_cursor())
    assert len(seen) == 2
    for path, authorization in seen:
        assert authorization == f"Bearer {TOKEN}"
        assert "api_key" not in path and TOKEN not in path
