"""The API key stays out of the urllib3 debug log and out of error texts."""
import json
import logging
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

from pytmdb import TMDBClient
from pytmdb.harvest.tmdb_movies import TMDBMoviesSource
from pytmdb.harvest.tmdb_tv import TMDBTVSource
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
            if self.path.startswith("/moved"):
                self.send_response(302)
                self.send_header("Location", self.path.replace("/moved", "/3", 1))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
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


def test_a_stealth_session_without_curl_cffi_logs_no_key(server, caplog, monkeypatch):
    url, seen = server
    for name in ("curl_cffi", "curl_cffi.const", "curl_cffi.requests"):
        monkeypatch.setitem(sys.modules, name, None)
    caplog.set_level(logging.DEBUG)
    key = "fedcba9876543210fedcba9876543210"  # no other test hides this one
    response = make_cf_session().get(f"{url}/moved", params={"api_key": key})
    assert len(seen) == 2
    assert "api_key=***" in caplog.text and key not in caplog.text
    assert key not in response.url
    assert [r.url for r in response.history] == [f"{url}/moved?api_key=***"]


@pytest.mark.parametrize("cls", [TMDBMoviesSource, TMDBTVSource])
def test_a_key_set_later_is_sent_and_masked(server, monkeypatch, caplog, cls):
    url, seen = server
    caplog.set_level(logging.DEBUG)
    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    source = cls(delay=0)
    source.base = f"{url}/discover"
    source.user_agent = "mine/1"
    later = "00112233445566778899aabbccddeeff"
    for key in (TOKEN, later, TOKEN):
        source.api_key = key
        source.fetch(source.initial_cursor())
    assert [a for _, a in seen] == [f"Bearer {TOKEN}", None, f"Bearer {TOKEN}"]
    assert f"api_key={later}" in seen[1][0]
    assert "api_key" not in seen[0][0] + seen[2][0]
    assert later not in caplog.text
    assert source.session().headers["User-Agent"] == "mine/1"


def test_a_malformed_log_call_does_not_raise():
    TMDBClient(api_key=KEY)
    POOL.filter(logging.LogRecord(POOL.name, logging.DEBUG, "f", 1, "%d", ("x",), None))


def test_the_retry_log_holds_no_key(caplog):
    caplog.set_level(logging.DEBUG)
    TMDBClient(api_key=KEY)
    logging.getLogger("urllib3.util.retry").debug("Retry: %s", f"/3?api_key={KEY}")
    assert caplog.messages == ["Retry: /3?api_key=***"]


def test_two_v4_tokens_do_not_share_a_cache_entry(server, tmp_path, monkeypatch):
    url, seen = server
    monkeypatch.setenv("PYTMDB_HTTP_CACHE", str(tmp_path))
    session = make_session()
    for token in ("eyJh.b.one", "eyJh.b.two", "eyJh.b.one"):
        session.get(f"{url}/3", headers={"Authorization": f"Bearer {token}"})
    assert [a for _, a in seen] == ["Bearer eyJh.b.one", "Bearer eyJh.b.two"]
