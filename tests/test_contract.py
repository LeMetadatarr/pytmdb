"""The error classes of the client contract. No network."""
import copy
import json
import logging
import pickle
import random
import traceback

import pytest
import requests

import pytmdb.errors

from pytmdb import AccessDenied, TMDBClient, TMDBError, Unavailable, UnreadableReply

KEY = "0123456789abcdef0123456789abcdef"  # a dummy v3 key
TOKEN = "eyJkdW1teSI6MX0.eyJkdW1teSI6Mn0.ZHVtbXk"  # a dummy v4 token
# the fields that the model reads; no reply is recorded in this repo
SEARCH = {"page": 1, "total_results": 2, "results": [
    {"id": 27205, "title": "Inception", "release_date": "2010-07-15", "popularity": 123.4,
     "vote_average": 8.4, "vote_count": 34000, "poster_path": "/p.jpg", "adult": False},
    {"id": 99999, "title": "Inception: Behind the Scenes"}]}
CALLS = {"search": lambda c: c.search_movie("Inception"), "best": lambda c: c.best_match("Inception")}


def reply(body="", status=200, headers=None):
    response = requests.Response()
    response.status_code, response.encoding = status, "utf-8"
    response._content = body.encode() if isinstance(body, str) else json.dumps(body).encode()
    response.headers.update(headers or {})
    response.url = "https://api.themoviedb.org/3/search/movie?api_key=***"
    response.request = requests.Request("GET", "https://api.themoviedb.org/3/search/movie",
                                        params={"api_key": KEY},
                                        headers={"Authorization": f"Bearer {TOKEN}"}).prepare()
    return response


def client(*answers, key=KEY, **kwargs):
    """A client whose session gives one answer after the other; the last one stays."""
    api = TMDBClient(api_key=key, **kwargs)
    api.asked, left = [], list(answers)

    def get(url, **options):
        api.asked.append(options)
        answer = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    api._session.get = get
    return api


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    slept = []
    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    monkeypatch.setattr("time.sleep", slept.append)
    return slept


def raised(call, *answers, **kwargs):
    with pytest.raises(TMDBError) as caught:
        CALLS[call](client(*answers, **kwargs))
    return caught.value


def holds_no_key(error):
    texts = [str(error), repr(error), "".join(traceback.format_exception(error)),
             repr(pickle.dumps(error))]
    for secret in (KEY, TOKEN):
        assert not any(secret in text for text in texts)


def copies(error):
    assert str(error) == error.args[0]
    for other in (pickle.loads(pickle.dumps(error)), copy.copy(error), copy.deepcopy(error)):
        assert type(other) is type(error) and str(other) == str(error) and other.status == error.status


@pytest.mark.parametrize("call", CALLS)
def test_the_reply_is_read(call):
    assert CALLS[call](client(reply(SEARCH)))


def test_no_match_is_empty():
    assert client(reply({"results": []})).search_movie("x") == []
    assert client(reply({"results": []})).best_match("x") is None


@pytest.mark.parametrize("call", CALLS)
def test_no_key_is_access_denied_without_a_request(call):
    api = client(reply(SEARCH), key="")
    with pytest.raises(AccessDenied) as caught:
        CALLS[call](api)
    assert api.asked == [] and caught.value.status is None


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("status, kind", [(401, AccessDenied), (403, AccessDenied), (404, Unavailable),
                                          (408, Unavailable), (500, Unavailable), (503, Unavailable)])
def test_an_http_error(call, status, kind):
    error = raised(call, reply({"status_code": 7}, status))
    assert isinstance(error, kind) and isinstance(error, requests.HTTPError)
    assert (error.status, error.response.status_code, error.retry_after) == (status, status, None)
    assert isinstance(error.__cause__, requests.HTTPError)
    holds_no_key(error)
    copies(error)


def test_a_block_page_is_not_a_refused_key():
    error = raised("search", reply("<html/>", 403, {"Content-Type": "text/html"}))
    assert type(error).__name__ == "Unavailable"


@pytest.mark.parametrize("cause", [requests.ConnectionError, requests.ReadTimeout, requests.TooManyRedirects,
                                   requests.exceptions.SSLError, requests.exceptions.ChunkedEncodingError,
                                   TimeoutError, RuntimeError])
def test_no_reply_is_unavailable_and_holds_no_key(cause):
    first = cause(f"failed for /3/search/movie?query=x&api_key={KEY}")
    error = raised("search", first)
    assert isinstance(error, Unavailable) and isinstance(error, cause)
    assert error.__cause__ is first and error.status is None
    holds_no_key(error)
    copies(error)


@pytest.mark.parametrize("cause", [requests.exceptions.InvalidURL, requests.exceptions.InvalidHeader])
def test_a_malformed_request_is_not_unavailable(cause):
    first = cause("bad")
    with pytest.raises(cause) as caught:
        client(first).search_movie("x")
    assert caught.value is first


@pytest.mark.parametrize("seconds", ["0", "60"])
def test_a_short_429_is_asked_again(seconds, waits):
    assert client(reply("", 429, {"Retry-After": seconds}), reply(SEARCH)).search_movie("x")
    assert waits == [float(seconds)]


@pytest.mark.parametrize("value, seconds, slept", [("61", 61.0, []), ("1", 1.0, [1.0, 1.0]),
                                                   (None, None, []), ("nan", None, [])])
def test_a_429_that_raises(value, seconds, slept, waits):
    error = raised("search", reply("", 429, {"Retry-After": value} if value else {}))
    assert (error.status, error.retry_after, waits) == (429, seconds, slept)


def test_the_time_limit():
    for api, seconds in ((client(reply(SEARCH)), 20), (client(reply(SEARCH), timeout=2), 2)):
        api.search_movie("x")
        assert api.asked[0]["timeout"] == seconds


@pytest.mark.parametrize("body", ["<html/>", "", '{"a": ' + "9" * 5000 + "}", "[" * 100000 + "]" * 100000,
                                  [], {}, {"results": None}, {"results": {}}, {"status_code": 34},
                                  {"results": [{}, "x"]}],
                         ids=["html", "empty", "huge", "deep", "list", "object", "null", "not a list",
                              "another layout", "no film"])
@pytest.mark.parametrize("call", CALLS)
def test_a_reply_that_cannot_be_read(call, body):
    error = raised(call, reply(body))
    assert isinstance(error, UnreadableReply) and isinstance(error, ValueError)
    holds_no_key(error)
    copies(error)


def test_a_bad_film_is_skipped_with_a_warning(caplog):
    found = client(reply({"results": [{"title": "no id"}, *SEARCH["results"]]})).search_movie("x")
    assert [m.id for m in found] == [27205, 99999]
    assert logging.WARNING in [r.levelno for r in caplog.records]


def test_damaged_replies_give_a_result_or_an_error_of_the_package():
    rng = random.Random(20261223)
    text = json.dumps(SEARCH)
    for number in range(1500):
        damaged = text
        for _ in range(rng.randint(1, 3)):
            start = rng.randrange(len(damaged) + 1)
            piece = rng.choice(["", "null", '"x"', "{}", "[]", "1e400", "-1", "}", '",', "9" * 30])
            damaged = damaged[:start] + piece + damaged[start + rng.randint(0, 12):]
        try:
            for call in CALLS.values():
                call(client(reply(damaged)))
        except TMDBError:
            pass
        except Exception as exc:
            raise AssertionError(f"reply {number}: {exc!r}: {damaged}") from exc


def fail(error):
    return client(error)


@pytest.mark.parametrize("secret", [TOKEN, KEY])
@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_a_key_with_a_line_break_is_in_no_text(secret, end):
    api = TMDBClient(api_key=secret + end)
    api.BASE = "http://127.0.0.1:9"  # nothing listens: no request leaves the machine
    with pytest.raises((ValueError, TMDBError)) as caught:
        api.search_movie("x")
    error = caught.value
    texts = [str(error), repr(error), "".join(traceback.format_exception(error)),
             repr(pickle.dumps(error))]
    assert not any(secret in text for text in texts)


def test_a_session_that_raises_a_package_error_gives_one_that_pickles():
    error = raised("search", pytmdb.errors.also(Unavailable, requests.Timeout)("inner"))
    assert isinstance(error, requests.Timeout)
    assert type(pickle.loads(pickle.dumps(error))) is type(error)


def test_a_base_that_python_cannot_join_is_left_out():
    assert pytmdb.errors.also(Unavailable, UnicodeDecodeError) is Unavailable


def test_errno_and_code_are_kept():
    first = ConnectionResetError(104, "reset")
    first.code = 56
    error = raised("search", first)
    assert (error.errno, error.strerror, error.code) == (104, "reset", 56)


@pytest.mark.parametrize("status,kind", [(302, Unavailable), (401, AccessDenied), (500, Unavailable)])
def test_an_error_of_get_that_carries_a_reply_keeps_it(status, kind):
    held = reply(status=status)
    error = raised("search", requests.HTTPError("hook", response=held))
    assert isinstance(error, kind) and error.status == status and error.response is held
    holds_no_key(error)


@pytest.mark.parametrize("status", [0, 200])
def test_a_transport_error_with_a_reply_below_400_has_no_status(status):
    class Refused(requests.Response):
        def raise_for_status(self):
            raise requests.HTTPError("cut", response=self)

    held = Refused()
    held.status_code = status
    error = raised("search", held)
    assert isinstance(error, Unavailable) and error.status is None and f"HTTP {status}" not in str(error)


def test_a_reply_without_headers():
    class Bare(requests.Response):
        def raise_for_status(self):
            raise requests.HTTPError("refused", response=self)

    held = Bare()
    held.status_code, held.headers = 429, None
    assert raised("search", held).status == 429


@pytest.mark.parametrize("cause", [requests.exceptions.ChunkedEncodingError, requests.ConnectionError])
def test_a_body_that_breaks_is_unavailable(cause):
    first = cause("cut")

    class Cut(requests.Response):
        def json(self, **kwargs):
            raise first

    held = Cut()
    held.status_code = 200
    error = raised("search", held)
    assert isinstance(error, Unavailable) and isinstance(error, cause) and error.__cause__ is first


def test_an_unreadable_json_reply_has_the_fields_of_a_decode_error():
    error = raised("search", reply("{oops"))
    assert error.msg and error.doc == "{oops" and error.pos == 1
    assert pickle.loads(pickle.dumps(error)).pos == 1


@pytest.mark.parametrize("value,seconds", [("1.5", None), ("1e3", None), (" 7 ", 7.0)])
def test_retry_after_is_whole_seconds(value, seconds):
    assert raised("search", reply(status=503, headers={"Retry-After": value})).retry_after == seconds


def held_url_reply(status=0):
    """A reply as curl_cffi gives it, with the key in each address."""
    url = f"https://api.themoviedb.org/3/search/movie?api_key={KEY}&query=x"
    hop = requests.Response()
    hop.status_code, hop.url = 302, url
    hop.headers["Location"] = url
    response = requests.Response()
    response.status_code, response.url, response.history = status, url, [hop]
    response.headers["Location"] = url
    response.redirect_url = url
    return response


@pytest.mark.parametrize("kind", [requests.Timeout, requests.ConnectionError, requests.TooManyRedirects])
def test_no_address_of_a_reply_holds_the_key(kind):
    held = held_url_reply()
    error = raised("search", kind("cut", response=held))
    holds_no_key(error)
    for reply_held in (error.response, *error.response.history, error.__cause__.response):
        assert KEY not in reply_held.url and KEY not in str(dict(reply_held.headers))
    assert KEY not in error.response.redirect_url


@pytest.mark.parametrize("token", ["eyJhIjox\nfQ.eyJiIjoyfQ.c2ln", "eyJhIjoxfQ.eyJiIjoy€Q.c2ln",
                                   "eyJhIjoxfQ.eyJiIjoyfQ.c2\r\nln"])
def test_a_token_that_cannot_be_sent_is_in_no_text(token):
    api = TMDBClient(api_key=token)
    api.BASE = "http://127.0.0.1:9"  # nothing listens: no request leaves the machine
    # curl_cffi sends such a header: the call then fails as an outage does
    with pytest.raises((requests.exceptions.InvalidHeader, Unavailable)) as caught:
        api.search_movie("x")
    error = caught.value
    texts = [str(error), repr(error), "".join(traceback.format_exception(error)),
             repr(pickle.dumps(error))]
    assert not any("eyJ" in text for text in texts)


@pytest.mark.parametrize("secret", [KEY, TOKEN])
@pytest.mark.parametrize("key", [" {}", "{}\n", "\t{} \r\n"])
def test_a_key_with_space_at_the_ends_is_sent_without_it(secret, key):
    api = client(reply(SEARCH), key=key.format(secret))
    assert api.search_movie("x")
    sent = api.asked[0]
    assert sent["params"].get("api_key", None) == (KEY if secret == KEY else None)
    assert sent["headers"].get("Authorization", None) == (f"Bearer {TOKEN}" if secret == TOKEN else None)


def test_a_page_out_of_range_raises():
    assert raised("search", reply({"status_code": 22}, 400)).status == 400


def test_a_challenge_page_with_status_200_is_unreadable():
    error = raised("search", reply("<html>Just a moment</html>", 200, {"Content-Type": "text/html"}))
    assert isinstance(error, UnreadableReply)


def test_scrub_cleans_the_next_request_and_the_raw_reply():
    url = f"https://api.themoviedb.org/3/search/movie?api_key={KEY}"
    held = reply(status=0)
    held._next = requests.Request("GET", url, headers={"Authorization": f"Bearer {TOKEN}"}).prepare()
    held.raw = type("Raw", (), {})()
    held.raw._request_url = url
    error = raised("search", requests.TooManyRedirects("loop", response=held))
    assert KEY not in error.response._next.url and "Authorization" not in error.response._next.headers
    assert KEY not in error.response.raw._request_url


@pytest.mark.parametrize("kind", [requests.exceptions.InvalidProxyURL, requests.exceptions.InvalidURL,
                                  requests.exceptions.MissingSchema])
def test_a_bad_address_with_a_token_keeps_its_class(kind):
    first = kind("bad address")
    with pytest.raises(kind) as caught:
        client(first, key=TOKEN).search_movie("x")
    assert caught.value is first


@pytest.mark.parametrize("status", [429, 500])
def test_a_reply_without_headers_and_status_code(status):
    class Bare:
        def raise_for_status(self):
            raise requests.HTTPError("refused", response=self)

    error = raised("search", Bare())
    assert isinstance(error, Unavailable) and error.status is None


def test_a_retry_after_that_is_a_number(waits):
    class Waits(requests.Response):
        def raise_for_status(self):
            raise requests.HTTPError("slow down", response=self)

    held = Waits()
    held.status_code, held.headers = 429, {"Retry-After": 99}
    assert raised("search", held).retry_after == 99.0


def test_errno_passes_through_copies():
    error = raised("search", ConnectionResetError(104, "reset"))
    for other in (pickle.loads(pickle.dumps(error)), copy.copy(error), copy.deepcopy(error)):
        assert (other.errno, other.strerror, str(other)) == (104, "reset", str(error))
