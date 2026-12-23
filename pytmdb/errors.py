"""The errors of this package.

An error from a request is also the error of ``requests`` or ``curl_cffi``
that the transport raised. No error holds the API key or token.
"""
from functools import lru_cache
from typing import Optional

import requests

from .transport import _public_url


class TMDBError(Exception):
    """Base class of every error that this package raises."""


class NotFound(TMDBError, requests.HTTPError):
    """TMDB answered that the item does not exist. The search never raises it."""

    status, retry_after = 404, None

    def __init__(self, message: str, *, response=None):
        Exception.__init__(self, message)
        self.response, self.request = response, getattr(response, "request", None)


class Unavailable(TMDBError, requests.RequestException):
    """No usable answer: time limit, connection, 429, 5xx or a block page."""

    def __init__(self, message: str, *, status: Optional[int] = None,
                 retry_after: Optional[float] = None, response=None, request=None):
        # no super(): the classes mixed in by also() take other arguments
        Exception.__init__(self, message)
        self.status, self.retry_after = status, retry_after
        self.response = response
        self.request = getattr(response, "request", None) if request is None else request


class AccessDenied(Unavailable):
    """No key, or HTTP 401 or 403 without a block page."""


class UnreadableReply(TMDBError, ValueError):
    """The reply is not the JSON that the call expects."""

    status, retry_after = None, None

    def __init__(self, message: str, *, response=None):
        Exception.__init__(self, message)
        self.response, self.request = response, getattr(response, "request", None)
        self.status = getattr(response, "status_code", None)


def _restore(kind: type, error: type, args: tuple) -> BaseException:
    """An unpickled error of the class that :func:`also` makes."""
    return also(kind, error)(*args)


@lru_cache(maxsize=None)
def also(kind: type, error: type) -> type:
    """*kind* as a subclass of *error* too, so ``except error`` catches it."""
    def reduce(self):
        return _restore, (kind, error, self.args), self.__dict__

    return type(kind.__name__, (kind, error), {"__reduce__": reduce})


def scrub(carrier) -> None:
    """Take the key and the token out of the requests that *carrier*, an error
    or a response, holds. A caller that logs or pickles it would see them."""
    response = getattr(carrier, "response", carrier)
    requests_held = [getattr(carrier, "request", None)]
    for reply in (response, *getattr(response, "history", [])):
        requests_held.append(getattr(reply, "request", None))
    for request in requests_held:
        if request is not None:
            if getattr(request, "url", None):
                request.url = _public_url(request.url)
            getattr(request, "headers", {}).pop("Authorization", None)


def request_failed(what: str, exc: Exception) -> Unavailable:
    """The error for a request that got no reply."""
    scrub(exc)
    text = str(exc)
    if _public_url(text) != text:
        exc.args = (_public_url(text),)
    return also(Unavailable, type(exc))(f"{what}: {type(exc).__name__}",
                                        request=getattr(exc, "request", None),
                                        response=getattr(exc, "response", None))


def refused(what: str, response, exc: Exception, retry_after: Optional[float]) -> Unavailable:
    """The error for a reply with an HTTP error status."""
    scrub(response)
    status = response.status_code
    denied = status in (401, 403) and "html" not in response.headers.get("Content-Type", "")
    return also(AccessDenied if denied else Unavailable, type(exc))(
        f"{what}: HTTP {status}", status=status, response=response, retry_after=retry_after)
