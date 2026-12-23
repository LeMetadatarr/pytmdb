"""Where the HTTP cache is used, and the values that turn it off. No network."""
import json

import pytest
import requests
from unblock_requests import CloudflareSession

from pytmdb import TMDBClient, transport
from pytmdb.harvest.tmdb_movies import TMDBMoviesSource
from pytmdb.harvest.tmdb_tv import TMDBTVSource
from pytmdb.transport import DiskCache

KEY = "0123456789abcdef0123456789abcdef"  # a dummy v3 key
SOURCES = [TMDBMoviesSource, TMDBTVSource]


def reply(url, status=200, content_type="application/json"):
    response = requests.Response()
    response.status_code, response.url, response.encoding = status, url, "utf-8"
    response.headers["Content-Type"] = content_type
    response._content = json.dumps({"results": [{"id": 1, "title": "x"}], "total_pages": 1}).encode()
    return response


@pytest.fixture
def sent(monkeypatch):
    """The requests that leave, with and without the stealth extra."""

    class Sent(list):
        answer: dict

    log = Sent()
    answer = {"status": 200, "content_type": "application/json"}

    def request(self, method, url, **kwargs):
        log.append((url, {**self.headers, **(kwargs.get("headers") or {})}))
        return reply(url, **answer)

    def send(self, request, **kwargs):
        log.append((request.url, dict(request.headers)))
        return reply(request.url, **answer)

    monkeypatch.setattr(CloudflareSession, "request", request)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.setenv("TMDB_API_KEY", KEY)
    monkeypatch.delenv("PYTMDB_HTTP_CACHE", raising=False)
    log.answer = answer
    return log


@pytest.mark.parametrize("source", SOURCES)
def test_a_harvest_sends_each_request_with_a_full_cache(source, sent, monkeypatch, tmp_path):
    """``--refresh`` must ask TMDB again: the harvest has its own checkpoint."""
    monkeypatch.setenv("PYTMDB_HTTP_CACHE", str(tmp_path))
    harvest = source(delay=0)
    harvest.user_agent = "mine/1"
    assert isinstance(harvest.session(), CloudflareSession)
    first = harvest.fetch(harvest.initial_cursor())
    assert harvest.fetch(harvest.initial_cursor()) == first and first[0]
    assert len(sent) == 2 and not list(tmp_path.glob("*.json"))
    assert sent[0][1]["User-Agent"] == "mine/1" and sent[0][1]["Accept"] == "application/json"
    # an entry of the same address is not replayed
    url, params = sent[0][0], {"api_key": KEY, "language": "en-US", "sort_by": "popularity.desc",
                               "page": 1, "include_adult": "false"}
    full = requests.Request("GET", url, params=params).prepare().url
    DiskCache(tmp_path, None).store("GET", full, None, reply(full))
    harvest.session().get(url, params=params)
    assert len(sent) == 3


def test_the_client_uses_the_cache_with_the_stealth_extra(sent, monkeypatch, tmp_path):
    monkeypatch.setenv("PYTMDB_HTTP_CACHE", str(tmp_path))
    assert TMDBClient().search_movie("x") == TMDBClient().search_movie("x")
    assert len(sent) == 1
    TMDBClient().search_movie("another")
    TMDBClient(api_key="eyJhIjoxfQ.eyJiIjoyfQ.c2ln").search_movie("x")
    assert len(sent) == 3


@pytest.mark.parametrize("answer", [{"status": 500}, {"content_type": "text/html"}])
def test_an_error_or_a_web_page_is_not_cached(answer, sent, monkeypatch, tmp_path):
    monkeypatch.setenv("PYTMDB_HTTP_CACHE", str(tmp_path))
    sent.answer.update(answer)
    session = transport.make_cf_session()
    for _ in range(2):
        session.get("https://api.themoviedb.org/3/x")
    assert len(sent) == 2


def test_without_the_variable_nothing_is_cached(sent):
    TMDBClient().search_movie("x")
    TMDBClient().search_movie("x")
    assert len(sent) == 2


@pytest.mark.parametrize("value", ["", "0", "false", "no", "off", "False", "FALSE", "OFF", " 0 "])
def test_the_values_that_turn_the_cache_off(value, sent, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    default = tmp_path / "default"
    default.mkdir()
    (default / "a.json").write_text("{}")
    monkeypatch.setattr(transport, "_DEFAULT_CACHE_DIR", default)
    monkeypatch.setenv("PYTMDB_HTTP_CACHE", value)
    TMDBClient().search_movie("x")
    TMDBClient().search_movie("x")
    assert len(sent) == 2
    assert transport.make_session().get_adapter("https://x")._cache is None
    state = transport.info()
    assert (state["enabled"], state["path"], state["entries"]) == (False, str(default), 1)
    assert transport.clear() == 1
    assert [p.name for p in tmp_path.iterdir()] == ["default"]


@pytest.mark.parametrize("value", ["1", "TRUE", "Yes", "On"])
def test_the_words_that_turn_the_cache_on_in_any_case(value, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(transport, "_DEFAULT_CACHE_DIR", tmp_path / "default")
    monkeypatch.setenv("PYTMDB_HTTP_CACHE", value)
    assert transport.info()["path"] == str(tmp_path / "default")
    assert transport._cache_from_env().directory == tmp_path / "default"
