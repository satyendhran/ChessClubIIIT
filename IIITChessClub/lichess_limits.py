"""Coordinate outbound Lichess requests across Django workers."""

from uuid import uuid4

from django.core.cache import cache


BACKOFF_KEY = "lichess:backoff"
REQUEST_LOCK_KEY = "lichess:request-lock"


def begin_request():
    if cache.get(BACKOFF_KEY):
        return None
    token = uuid4().hex
    if not cache.add(REQUEST_LOCK_KEY, token, timeout=30):
        return None
    if cache.get(BACKOFF_KEY):
        end_request(token)
        return None
    return token


def end_request(token):
    if cache.get(REQUEST_LOCK_KEY) == token:
        cache.delete(REQUEST_LOCK_KEY)


def back_off():
    cache.set(BACKOFF_KEY, True, timeout=60)
