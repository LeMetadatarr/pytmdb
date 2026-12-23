import logging
import os
import time
from email.utils import parsedate_to_datetime
from typing import List, Optional, Tuple

from requests.exceptions import InvalidHeader

from .errors import AccessDenied, UnreadableReply, not_json, refused, request_failed
from .version import __version__
from .transport import _public_url, make_cf_session, tmdb_auth

# Canonical user-agent string for this client. Keeping this in one place
# means a version bump doesn't need to touch the client constructor.
_USER_AGENT = f"pytmdb/{__version__}"

from .models import TMDBMovie

LOG = logging.getLogger("pytmdb.client")

#: A 429 that asks for a longer wait than this raises at once.
MAX_RETRY_WAIT = 60.0
_ATTEMPTS = 3


def _retry_after(response) -> Optional[float]:
    """The ``Retry-After`` of *response* in seconds, given as such or as a date."""
    value = (getattr(response, "headers", None) or {}).get("Retry-After")
    if value is None:
        return None
    value = str(value).strip()  # a reply of the caller can hold a number
    if value.isdecimal():
        return float(value)
    try:
        return max(parsedate_to_datetime(value).timestamp() - time.time(), 0.0)
    except (TypeError, ValueError, OverflowError):
        return None


class TMDBClient:
    """Client for the TMDB (The Movie Database) search API
    (https://developer.themoviedb.org/reference/search-movie).

    Requires a ``TMDB_API_KEY`` — pass one explicitly or set the
    ``TMDB_API_KEY`` environment variable. Uses the same anti-bot transport
    (:func:`pytmdb.transport.make_cf_session`) as metadatarr's resolver
    provider this was extracted from.

    A search gives an empty result only when TMDB has no match. A failure
    raises a :class:`~pytmdb.errors.TMDBError`.
    """

    BASE = "https://api.themoviedb.org/3"

    def __init__(self, api_key: Optional[str] = None, user_agent: str = _USER_AGENT,
                 timeout: float = 20):
        """*timeout* is the time limit of one request, in seconds."""
        self.timeout = timeout
        self.api_key = (api_key or os.environ.get("TMDB_API_KEY", "")).strip()
        self._session = make_cf_session()
        try:
            self._session.headers["User-Agent"] = user_agent
        except Exception:
            pass

    def is_available(self) -> bool:
        return bool(self.api_key)

    def _get(self, path: str, **params):
        """The JSON of *path*. A 429 with a short ``Retry-After`` is asked again."""
        what = f"GET {path}"
        if not self.api_key:
            raise AccessDenied(f"{what}: no TMDB API key")
        auth, headers = tmdb_auth(self.api_key)
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                r = self._session.get(f"{self.BASE}{path}", params={**params, **auth},
                                      headers=headers, timeout=self.timeout)
            # RuntimeError: a stealth session that only got a block page
            # ValueError: http.client raises UnicodeEncodeError for a header
            except (OSError, RuntimeError, ValueError) as exc:
                if isinstance(exc, ValueError):  # a malformed URL or header
                    # the header itself was refused: its text can quote the token
                    if headers and (isinstance(exc, InvalidHeader)
                                    or "header value" in str(exc).lower()
                                    or self.api_key in str(getattr(exc, "object", ""))):
                        raise InvalidHeader(f"{what}: the key cannot be sent") from None
                    if _public_url(str(exc)) != str(exc):
                        raise type(exc)(_public_url(str(exc))) from None
                    raise
                reply = getattr(exc, "response", None)
                if (getattr(reply, "status_code", None) or 0) >= 400:  # raised by a hook
                    raise refused(what, reply, exc, _retry_after(reply)) from exc
                raise request_failed(what, exc) from exc
            try:
                r.raise_for_status()
                break
            except OSError as exc:
                status = getattr(r, "status_code", None)
                wait = _retry_after(r) if status in (429, 503) else None
                if status != 429 or wait is None or wait > MAX_RETRY_WAIT or attempt == _ATTEMPTS:
                    raise refused(what, r, exc, wait) from exc
                time.sleep(wait)
        try:
            return r.json()
        except (ValueError, RecursionError) as exc:  # huge integer, deep nesting
            raise not_json(what, r, exc) from exc
        except OSError as exc:  # a streaming session: the body breaks while it is read
            raise request_failed(what, exc) from exc

    # ------------------------------------------------------------------
    # Movie search
    # ------------------------------------------------------------------

    def search_movie(self, query: str, page: int = 1) -> List[TMDBMovie]:
        """Raw ``/search/movie`` results, in TMDB's own relevance order."""
        data = self._get("/search/movie", query=query, page=page)
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise UnreadableReply("GET /search/movie: the reply holds no 'results' list")
        out = []
        for r in results:
            try:
                out.append(TMDBMovie.model_validate(r))
            except ValueError as exc:
                LOG.warning("skipped a search result that is no film: %s", exc)
        if results and not out:
            raise UnreadableReply("GET /search/movie: no result of the reply is a film")
        return out

    def best_match(self, title: str, year: Optional[int] = None) -> Optional[Tuple[TMDBMovie, float]]:
        """Search *title* and return the ``(movie, confidence)`` pair TMDB
        best agrees with, using the same title/year heuristic metadatarr's
        resolver provider used:

        - exact (case-insensitive) title match + year within 1 → 0.95
        - exact title match, no/mismatched year → 0.85
        - substring match either direction → 0.60
        - otherwise → 0.35 (first result, as a low-confidence fallback)
        """
        results = self.search_movie(title)
        if not results:
            return None

        query = title.lower()
        best: Optional[TMDBMovie] = None
        best_confidence = -1.0

        for movie in results:
            candidate_title = (movie.title or "").lower()
            result_year = movie.year

            if candidate_title == query:
                if year and result_year and abs(year - result_year) <= 1:
                    confidence = 0.95
                else:
                    confidence = 0.85
            elif query in candidate_title or candidate_title in query:
                confidence = 0.60
            else:
                confidence = 0.35

            if confidence > best_confidence:
                best_confidence = confidence
                best = movie

        if best is None:
            best = results[0]
            best_confidence = 0.35

        return best, best_confidence
