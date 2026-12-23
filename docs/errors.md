# Errors
<!-- agent-hint
covers: the error classes of pytmdb and what the search raises, by version
source: pytmdb/errors.py, pytmdb/client.py
generated: no
verify: python -m pytest tests/test_contract.py
see: ../README.md
-->

`search_movie` gives an empty list, and `best_match` gives `None`, only when TMDB has no match. A failure raises a subclass of `pytmdb.TMDBError`.

## Classes

| Class | When | Attributes | Also caught as |
| :--- | :--- | :--- | :--- |
| `Unavailable` | Time limit, connection, 429, 5xx, a block page, any other error status | `status`, `retry_after`, `response` | The error of the transport |
| `AccessDenied` | No key, or 401 or 403 that is not a web page. Subclass of `Unavailable` | As `Unavailable` | `requests.HTTPError` for 401 and 403 |
| `UnreadableReply` | A reply that is not readable JSON, has no `results` list, or holds no film. A challenge page with status 200 is one, without the stealth extra | `status`, `response` | `ValueError` |
| `NotFound` | The search does not raise it: an empty list means no match | `status`, `retry_after`, `response` | `requests.HTTPError` |

"The error of the transport" is the error that `requests` or `curl_cffi` raised, such as `requests.Timeout`. It is also the `__cause__`. `status` is `None` when there is no reply, and on `UnreadableReply` for a reply of a wrong layout.

A malformed URL or header raises the error of `requests`, such as `requests.exceptions.InvalidURL`, and not an error of this package. A token that cannot go in a header raises `requests.exceptions.InvalidHeader`, without the token. Spaces and line breaks at the ends of a key are removed.

TMDB refuses a page number out of its range, so that call raises `Unavailable`.

A result that is no film is skipped with a warning. After a 429 with a `Retry-After` of 60 seconds or less, the call waits and asks again, three attempts in total. A request waits 20 seconds at most, or the `timeout` of the client.

No error holds the key or the token in its text, its traceback or its pickle.

## By version

| Case | 0.1.4a2 and earlier | Later |
| :--- | :--- | :--- |
| No key | Empty list, `None` | `AccessDenied` |
| Refused key | Empty list, `None` | `AccessDenied` |
| Outage, error status, time limit | Empty list, `None` | `Unavailable` |
| Reply that cannot be read | Empty list, `None` | `UnreadableReply` |
| Page number out of range | Empty list | `Unavailable` |

## Example

The output is that of a machine without the variable `TMDB_API_KEY`.

```python
from pytmdb import AccessDenied, TMDBClient

client = TMDBClient(api_key="")
if not client.is_available():
    print("no key")
try:
    client.search_movie("Inception")
except AccessDenied as error:
    print(error)
```

```text
no key
GET /search/movie: no TMDB API key
```

---
[← Prev](client.md) · [Home](index.md) · [Next →](harvest.md)
