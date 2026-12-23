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
    # a class made here is not joined a second time: it could not be pickled
    if "_joined" in error.__dict__:
        return also(kind, error.__dict__["_joined"])

    def reduce(self):
        state = dict(self.__dict__)
        for name in ("errno", "strerror"):  # not in __dict__
            if getattr(self, name, None) is not None:
                state[name] = getattr(self, name)
        return _restore, (kind, error, self.args), state

    try:
        return type(kind.__name__, (kind, error), {"__reduce__": reduce, "_joined": error})
    except TypeError:  # Python cannot join the two classes
        return kind


def scrub(carrier) -> None:
    """Take the key and the token out of the requests and the replies that
    *carrier*, an error or a response, holds. A caller that logs or pickles it
    would see them."""
    response = getattr(carrier, "response", carrier)
    requests_held = [getattr(carrier, "request", None)]
    for reply in (response, *getattr(response, "history", [])):
        requests_held.append(getattr(reply, "request", None))
        requests_held.append(getattr(reply, "_next", None))  # of a redirect loop
        raw = getattr(reply, "raw", None)
        if isinstance(getattr(raw, "_request_url", None), str):
            raw._request_url = _public_url(raw._request_url)
        for name in ("url", "redirect_url"):
            if isinstance(getattr(reply, name, None), str):
                setattr(reply, name, _public_url(getattr(reply, name)))
        headers = getattr(reply, "headers", None) or {}
        for name in ("Location", "location"):
            if headers.get(name):
                headers[name] = _public_url(headers[name])
    for request in requests_held:
        if request is not None:
            if getattr(request, "url", None):
                request.url = _public_url(request.url)
            getattr(request, "headers", {}).pop("Authorization", None)


def request_failed(what: str, exc: Exception) -> Unavailable:
    """The error for a request that got no usable reply."""
    scrub(exc)
    text = str(exc)
    if _public_url(text) != text:
        exc.args = (_public_url(text),)
    reply = getattr(exc, "response", None)
    status = getattr(reply, "status_code", None)
    # curl_cffi gives 0 for no reply and 200 for a reply that was cut
    error = also(Unavailable, type(exc))(
        f"{what}: {type(exc).__name__}", request=getattr(exc, "request", None), response=reply,
        status=status if isinstance(status, int) and status >= 300 else None)
    for name in ("errno", "strerror", "code"):
        if getattr(exc, name, None) is not None:
            setattr(error, name, getattr(exc, name))
    return error


def refused(what: str, response, exc: Exception, retry_after: Optional[float]) -> Unavailable:
    """The error for a reply with an HTTP error status."""
    status = getattr(response, "status_code", None)
    if isinstance(status, int) and status < 400:
        return request_failed(what, exc)
    scrub(response)
    denied = status in (401, 403) and "html" not in (getattr(response, "headers", None) or {}).get("Content-Type", "")
    error = also(AccessDenied if denied else Unavailable, type(exc))(
        f"{what}: HTTP {status}", status=status, response=response, retry_after=retry_after)
    if getattr(exc, "code", None) is not None:  # curl_cffi
        error.code = exc.code
    return error


def not_json(what: str, response, exc: Exception) -> UnreadableReply:
    """The error for a reply that cannot be read as JSON."""
    scrub(response)
    error = also(UnreadableReply, type(exc))(f"{what}: the reply is not readable JSON",
                                             response=response)
    # what a JSONDecodeError tells a caller
    for name in ("msg", "doc", "pos", "lineno", "colno"):
        if hasattr(exc, name):
            setattr(error, name, getattr(exc, name))
    return error
