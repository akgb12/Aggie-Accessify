from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest


def client_ip(request: HttpRequest) -> str:
    # Who is asking. Behind the Cloudflare Worker every request arrives from Cloudflare, so the
    # Worker names the person's address in X-Client-IP; that is believed only when the request
    # also carried the Worker's origin key (checked in config.middleware). Behind the server's
    # own web server, the last X-Forwarded-For entry is the one it added itself.
    if settings.ORIGIN_KEY:
        named = request.headers.get("X-Client-IP", "").strip()
        if named:
            return named[:64]
    if settings.BEHIND_PROXY:
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",")[-1].strip()[:64]
    return request.META.get("REMOTE_ADDR", "")


def _key(scope: str, who: str) -> str:
    return f"throttle:{scope}:{who}"


def over_limit(scope: str, who: str, limit: int) -> bool:
    # True once something has been counted limit times in its window
    return cache.get(_key(scope, who), 0) >= limit


def count(scope: str, who: str, window_seconds: int) -> int:
    # Count one more; the window starts at the first count and is not stretched by later ones
    key = _key(scope, who)
    cache.add(key, 0, window_seconds)
    try:
        return cache.incr(key)
    except ValueError:
        # The window ran out between the two calls
        cache.set(key, 1, window_seconds)
        return 1


def forget(scope: str, who: str) -> None:
    cache.delete(_key(scope, who))
