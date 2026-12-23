# Search films
<!-- agent-hint
covers: TMDBClient, TMDBMovie, best_match, errors, HTTP cache
source: pytmdb/client.py, pytmdb/models.py, pytmdb/transport.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: keys.md
-->

`TMDBClient(api_key=None)` searches films. It has no TV search.

| Call | Result |
| :--- | :--- |
| `search_movie(query, page=1)` | A list of `TMDBMovie`, in the order of TMDB |
| `best_match(title, year=None)` | `(film, confidence)`, or `None` |
| `is_available()` | `True` when there is a key |

**A failed request gives an empty list, and `best_match` gives `None`.** This is also the result without a key, with a refused key, and when nothing matches. The client does not tell these apart. A request waits 20 seconds at most.

`best_match` reads the first page. Its confidence is 0.95 for the same title (upper and lower case do not count; `original_title` is not read) and a year that differs by 1 at most, 0.85 for the same title, 0.60 when one title contains the other, and 0.35 otherwise.

`TMDBMovie` has `id`, `title`, `original_title`, `original_language`, `overview`, `release_date`, `popularity`, `vote_average`, `vote_count`, `poster_path`, `backdrop_path`, `adult` and `year`.

## The stealth extra

With `unblock_requests` installed, the client and the harvest send their requests through a `CloudflareSession`. Without it, they use a `requests` session of pytmdb.

## Cache

The cache is off. Set `PYTMDB_HTTP_CACHE` to `1`, `true`, `yes` or `on` for the folder `~/.cache/pytmdb/http`, or to another folder. Unset, empty, `0`, `false`, `no` and `off` turn the cache off. The search and the harvest use it, with and without the stealth extra. With the stealth extra, a web page is not kept.

An answer with status 200 is used again for 24 hours. `PYTMDB_HTTP_CACHE_TTL` sets the number of seconds, and `0` keeps answers without a limit. `pytmdb.transport.info()` describes the cache and `clear()` deletes it.

A cache file holds no key. At its first use, the cache deletes files that have a key or cannot be read.

---
[← Prev](keys.md) · [Home](index.md) · [Next →](harvest.md)
