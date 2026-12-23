"""Shared HTTP transport for every first-party request in the package.

A single :func:`make_session` builds a :class:`requests.Session` whose adapter
provides two things every provider and client benefits from:

- **Per-host rate limiting** — a process-wide :class:`HostRateLimiter` spaces
  requests to throttled hosts (see :data:`BUILTIN_RATE_LIMITS`), so the
  concurrent fan-out cannot burst a single host through several providers that
  share it.
- **Opt-in disk caching** — GET/HEAD responses with status ``200`` are stored
  on disk when ``PYTMDB_HTTP_CACHE`` is set, using stdlib only (hashlib,
  json, base64).

Scope: this applies to HTTP issued directly by this package. Providers whose
network access happens inside sibling libraries reach the network through those
libraries' own sessions and are not covered here.

Environment variables
---------------------
``PYTMDB_HTTP_CACHE``
    Set to ``1``, ``true``, ``yes`` or ``on``, in any case, to cache in
    ``~/.cache/pytmdb/http``, or to the path of a directory (e.g.
    ``/tmp/my_cache``).  Unset, empty, ``0``, ``false``, ``no`` and ``off``,
    in any case, turn the cache off.

``PYTMDB_HTTP_CACHE_TTL``
    Cache TTL in seconds.  Defaults to ``86400`` (24 h).
    Set to ``0`` to cache indefinitely.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple
from urllib.parse import quote_plus, urlsplit

import requests
import requests.adapters

LOG = logging.getLogger("pytmdb.transport")

_DEFAULT_CACHE_DIR = Path.home() / ".cache" / "pytmdb" / "http"
_DEFAULT_TTL = 86400

# Minimum seconds between requests per host, from each service's published
# policy.  Unlisted hosts are not throttled (default interval 0.0).
BUILTIN_RATE_LIMITS: Dict[str, float] = {
    "musicbrainz.org": 1.0,   # https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting — 1 req/s
    "api.discogs.com": 1.0,   # https://www.discogs.com/developers — 60 req/min authenticated
    "www.wikidata.org": 0.5,  # https://www.wikidata.org/wiki/Wikidata:Data_access — courteous 2 req/s
}


# ---------------------------------------------------------------------------
# Per-host rate limiter
# ---------------------------------------------------------------------------

class HostRateLimiter:
    """Per-host minimum-interval limiter (thread-safe).

    Blocks the calling thread until the host's interval has elapsed. The next
    permitted moment is reserved under the lock and the sleep happens outside
    it, so concurrent callers to the same host queue rather than collide.
    """

    def __init__(self, default_interval: float = 0.0,
                 per_host: Optional[Dict[str, float]] = None,
                 time_func: Callable[[], float] = time.monotonic,
                 sleep_func: Callable[[float], None] = time.sleep) -> None:
        self._default = default_interval
        self._per_host: Dict[str, float] = dict(per_host or {})
        self._last: Dict[str, float] = {}
        self._lock = threading.Lock()
        self._time = time_func
        self._sleep = sleep_func

    def set_interval(self, host: str, interval: float) -> None:
        with self._lock:
            self._per_host[host.lower()] = interval

    def wait(self, host: str) -> None:
        host = host.lower()
        with self._lock:
            interval = self._per_host.get(host, self._default)
            if interval <= 0:
                return
            now = self._time()
            last = self._last.get(host)
            earliest = now if last is None else last + interval
            if earliest <= now:
                self._last[host] = now
                return
            # Reserve this host's slot before releasing the lock so a peer
            # thread queues behind us instead of racing to the same instant.
            self._last[host] = earliest
            sleep_for = earliest - now
        self._sleep(sleep_for)


# masking too much only shortens a log line, so any name that ends like a key counts
_SECRET_PARAM = re.compile(
    r"([?&;#](?:[\w.%\[\]-]*(?:key|token|secret|passw(?:or)?d|pwd|signature|credentials?)"
    r"|sig|auth|authorization|jwt|sid|session_?id)(?:\[\]|%5B%5D)?=)[^&;#\s'\"]+",
    re.IGNORECASE)


def _public_url(url: str) -> str:
    """*url* with its credential parameters masked, for logs and files."""
    return _SECRET_PARAM.sub(r"\1***", url)


class _HideKeys(logging.Filter):
    """Masks the keys that this package sends; a log line without one stays as
    it is."""

    pairs: frozenset = frozenset()  # "name=value", as in a URL

    def filter(self, record):
        try:
            message = masked = record.getMessage()
        except Exception:
            return True  # a malformed call is for the handler to report
        for pair in self.pairs:
            name = pair.partition("=")[0]
            masked = re.sub(re.escape(pair) + r"(?![^&;#\s'\"])", lambda m: f"{name}=***", masked)
        if masked != message:
            record.msg, record.args = masked, None
        return True


_LOG_FILTER = _HideKeys()
_LOG_LOCK = threading.Lock()
# the loggers that print the path of a request
_URL_LOGGERS = ("urllib3.connectionpool", "urllib3.util.retry")


def _hide_from_log(url: str) -> None:
    """Keep the credential parameters of *url* out of the urllib3 log."""
    pairs = {m.group(0)[1:] for m in _SECRET_PARAM.finditer(url)}
    if pairs:
        with _LOG_LOCK:
            _LOG_FILTER.pairs |= pairs
        for name in _URL_LOGGERS:
            logging.getLogger(name).addFilter(_LOG_FILTER)  # once


def tmdb_auth(key: str) -> Tuple[Dict[str, str], Dict[str, str]]:
    """``(params, headers)`` that send *key* to TMDB. A v4 token (a JWT) goes
    in the ``Authorization`` header; TMDB takes a v3 key only in the query."""
    if key.startswith("eyJ") and key.count(".") == 2:
        return {}, {"Authorization": f"Bearer {key}"}
    if key:
        _hide_from_log("?api_key=" + quote_plus(key))
    return {"api_key": key}, {}


# written after a complete purge, so later processes do not read every entry again
_PURGED_MARKER = ".secrets-purged"
_ENTRY_NAME = re.compile(r"[0-9a-f]{40}")  # the name of a cache entry


@lru_cache(maxsize=None)
def _purge_secrets(directory: Path) -> None:
    """Once for each cache directory, delete the entries that hold a URL with a
    credential. A purge that does not finish runs again in the next process."""
    marker = directory / _PURGED_MARKER
    if marker.exists():
        return
    complete = True
    for path in directory.glob("*.json"):
        try:
            try:
                entry = json.loads(path.read_text(encoding="utf-8"))
                stale = "content_b64" in entry and _public_url(entry["url"]) != entry["url"]
            except ValueError:  # a cut entry may hold a key, and nothing can read it
                stale = bool(_ENTRY_NAME.fullmatch(path.stem))
            except (KeyError, TypeError):  # not an entry of this cache
                continue
            if stale:
                path.unlink(missing_ok=True)
        except OSError:
            complete = False
    if complete:
        try:
            marker.touch()
        except OSError:  # a read-only directory
            pass


# ---------------------------------------------------------------------------
# Disk cache
# ---------------------------------------------------------------------------

_OFF = ("", "0", "false", "no", "off")


def _resolve_dir(env_value: str) -> Path:
    v = env_value.strip()
    if v.lower() not in _OFF + ("1", "true", "yes", "on"):
        return Path(v).expanduser()
    return _DEFAULT_CACHE_DIR


def tmdb_session_auth(session: requests.Session, key: str,
                      sent: Optional[str]) -> Tuple[Dict[str, str], Optional[str]]:
    """:func:`tmdb_auth` for a session that carries the header. *sent* is the
    header set by the last call. Returns the parameters and the new header."""
    params, headers = tmdb_auth(key)
    if sent and session.headers.get("Authorization") == sent:
        del session.headers["Authorization"]
    session.headers.update(headers)
    return params, headers.get("Authorization")


def _cache_key(method: str, url: str, body: Optional[bytes],
               authorization: Optional[str] = None) -> str:
    h = hashlib.sha1()
    h.update(method.upper().encode())
    h.update(url.encode())
    if body:
        h.update(body if isinstance(body, bytes) else str(body).encode())
    if authorization:
        h.update(authorization.encode())
    return h.hexdigest()


def _make_response(entry: dict) -> requests.Response:
    """Reconstruct a minimal :class:`requests.Response` from a cache entry."""
    from requests.structures import CaseInsensitiveDict

    r = requests.Response()
    r.status_code = entry["status_code"]
    r.headers = CaseInsensitiveDict(entry.get("headers", {}))
    r.encoding = entry.get("encoding") or "utf-8"
    r.url = entry.get("url", "")
    r._content = base64.b64decode(entry["content_b64"])
    r._content_consumed = True
    return r


class DiskCache:
    """On-disk store for GET/HEAD responses, keyed by method+url+body."""

    def __init__(self, directory: Path, ttl: Optional[int]) -> None:
        self.directory = directory
        self.ttl = ttl  # None = no expiry
        self.directory.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def get(self, method: str, url: str, body: Optional[bytes],
            authorization: Optional[str] = None) -> Optional[requests.Response]:
        _purge_secrets(self.directory)
        path = self._path(_cache_key(method, url, body, authorization))
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if self.ttl:
            age = time.time() - data.get("ts", 0)
            if age > self.ttl:
                try:
                    path.unlink()
                except OSError:
                    pass
                return None
        LOG.debug("http_cache HIT  %s", _public_url(url))
        return _make_response(data)

    def store(self, method: str, url: str, body: Optional[bytes],
              response: requests.Response,
              authorization: Optional[str] = None) -> None:
        _purge_secrets(self.directory)
        path = self._path(_cache_key(method, url, body, authorization))
        try:
            entry = {
                "ts": time.time(),
                "status_code": response.status_code,
                "headers": dict(response.headers),
                "encoding": response.encoding,
                "url": _public_url(response.url),
                "content_b64": base64.b64encode(response.content).decode("ascii"),
            }
            path.write_text(json.dumps(entry, separators=(",", ":")), encoding="utf-8")
        except Exception as exc:
            LOG.debug("http_cache write failed: %s", exc)


def _cache_from_env() -> Optional[DiskCache]:
    """Build a :class:`DiskCache` from the environment, or ``None`` if off."""
    env = os.environ.get("PYTMDB_HTTP_CACHE", "").strip()
    if env.lower() in _OFF:
        return None
    ttl_raw = os.environ.get("PYTMDB_HTTP_CACHE_TTL", str(_DEFAULT_TTL)).strip()
    try:
        ttl_val = int(ttl_raw)
        ttl: Optional[int] = ttl_val if ttl_val > 0 else None
    except ValueError:
        LOG.warning("Invalid PYTMDB_HTTP_CACHE_TTL %r — using default", ttl_raw)
        ttl = _DEFAULT_TTL
    cache = DiskCache(_resolve_dir(env), ttl)
    LOG.info("HTTP cache enabled: path=%s ttl=%s",
             cache.directory, f"{ttl}s" if ttl else "∞")
    return cache


# ---------------------------------------------------------------------------
# Adapter + session factory
# ---------------------------------------------------------------------------

# Shared across every session so per-host spacing is coordinated process-wide.
_GLOBAL_LIMITER = HostRateLimiter(per_host=BUILTIN_RATE_LIMITS)


class CachingRateLimitedAdapter(requests.adapters.HTTPAdapter):
    """HTTPAdapter that applies :meth:`HostRateLimiter.wait` before each send
    and serves/writes the disk cache for GET/HEAD ``200`` responses."""

    def __init__(self, limiter: HostRateLimiter,
                 cache: Optional[DiskCache] = None, **kwargs) -> None:
        self._limiter = limiter
        self._cache = cache
        super().__init__(**kwargs)

    def send(self, request, **kwargs):  # type: ignore[override]
        _hide_from_log(request.url)
        host = urlsplit(request.url).netloc.lower()
        self._limiter.wait(host)

        cacheable = self._cache is not None and request.method.upper() in ("GET", "HEAD")
        if not cacheable:
            return self._send_masked(request, **kwargs)

        authorization = request.headers.get("Authorization")
        hit = self._cache.get(request.method, request.url, request.body, authorization)
        if hit is not None:
            return hit
        LOG.debug("http_cache MISS %s", _public_url(request.url))
        response = self._send_masked(request, **kwargs)
        if response.status_code == 200:
            self._cache.store(request.method, request.url, request.body, response,
                              authorization)
        return response

    def _send_masked(self, request, **kwargs):
        """Send, with no credential in the URL of an error or of the response,
        which ``raise_for_status`` quotes."""
        try:
            response = super().send(request, **kwargs)
        except requests.RequestException as exc:
            text = str(exc)
            if _public_url(text) == text:
                raise
            raise type(exc)(_public_url(text), request=exc.request) from None
        response.url = _public_url(response.url)
        return response


def make_cf_session(cache: bool = True):
    """Return an anti-bot session for hosts guarded by Cloudflare (TMDB has
    been observed behind Cloudflare from some networks).

    Prefers the org's :class:`unblock_requests.CloudflareSession` (curl_cffi
    impersonation) when the optional ``[stealth]`` extra is installed;
    otherwise falls back to a plain :func:`make_session` so the base install
    works without the extra.
    """
    try:
        from unblock_requests import CloudflareSession
    except ImportError:
        return make_session(cache=cache)

    disk = _cache_from_env() if cache else None

    class MaskedCloudflareSession(CloudflareSession):
        def request(self, method, url, **kwargs):
            sent = None
            try:  # without curl_cffi, urllib3 sends and logs the request
                sent = self.prepare_request(requests.Request(
                    method, url, params=kwargs.get("params"), headers=kwargs.get("headers")))
                _hide_from_log(sent.url)
            except (requests.RequestException, ValueError, TypeError):
                pass  # the send below raises for it
            # this session does not send through the caching adapter
            cacheable = (disk is not None and sent is not None and not kwargs.get("stream")
                         and method.upper() in ("GET", "HEAD"))
            if cacheable:
                authorization = sent.headers.get("Authorization")
                hit = disk.get(method, sent.url, None, authorization)
                if hit is not None:
                    return hit
            response = super().request(method, url, **kwargs)
            for reply in (*response.history, response):
                reply.url = _public_url(reply.url)  # raise_for_status quotes it
            # a challenge page can come with status 200
            if (cacheable and response.status_code == 200
                    and "html" not in response.headers.get("Content-Type", "")):
                disk.store(method, sent.url, None, response, authorization)
            return response

    return MaskedCloudflareSession()


def make_session(rate_limits: Optional[Dict[str, float]] = None,
                 cache: bool = True) -> requests.Session:
    """Build a :class:`requests.Session` mounting :class:`CachingRateLimitedAdapter`
    on ``http://`` and ``https://``.

    *rate_limits* registers or overrides per-host minimum intervals (seconds) on
    the shared limiter, so a caller with a stricter policy (e.g. a token-scoped
    limit) can tighten a host without weakening it for others.

    With *cache* off, the session does not use the HTTP cache of the
    environment.
    """
    if rate_limits:
        for host, interval in rate_limits.items():
            _GLOBAL_LIMITER.set_interval(host, interval)

    adapter = CachingRateLimitedAdapter(_GLOBAL_LIMITER, _cache_from_env() if cache else None)
    session = requests.Session()
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


# ---------------------------------------------------------------------------
# Cache maintenance utilities
# ---------------------------------------------------------------------------

def clear() -> int:
    """Delete all cached response files. Returns the number of files removed."""
    d = _resolve_dir(os.environ.get("PYTMDB_HTTP_CACHE", ""))
    if not d.is_dir():
        return 0
    count = 0
    for p in d.glob("*.json"):
        try:
            p.unlink()
            count += 1
        except OSError:
            pass
    LOG.info("HTTP cache cleared: %d file(s) removed from %s", count, d)
    return count


def info() -> dict:
    """Return a dict describing the current cache state."""
    env = os.environ.get("PYTMDB_HTTP_CACHE", "").strip()
    d = _resolve_dir(env)
    files = list(d.glob("*.json")) if d.is_dir() else []
    ttl_raw = os.environ.get("PYTMDB_HTTP_CACHE_TTL", str(_DEFAULT_TTL)).strip()
    try:
        ttl_val = int(ttl_raw)
        ttl: Optional[int] = ttl_val if ttl_val > 0 else None
    except ValueError:
        ttl = _DEFAULT_TTL
    return {
        "enabled": env.lower() not in _OFF,
        "path": str(d),
        "ttl": ttl,
        "entries": len(files),
        "size_bytes": sum(f.stat().st_size for f in files),
    }
