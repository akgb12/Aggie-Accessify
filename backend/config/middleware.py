import hmac
import logging
import re
import time
import uuid

from django.conf import settings
from django.http import JsonResponse

logger = logging.getLogger("config.requests")

# The container health check asks the app directly, not through the Worker
OPEN_PATHS = {"/api/health"}
# A request id passed on from in front (Cloudflare's ray id, through the Worker) is kept when it
# looks like one, so one id follows a request from the edge to these logs
REQUEST_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
# Requests slower than this are logged, to find what needs speeding up or limiting
SLOW_SECONDS = 5.0


class RequestIdMiddleware:
    # Gives every request an id, sent back in X-Request-ID and quoted in error messages, so a
    # problem someone reports can be found in the logs
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        given = request.headers.get("X-Request-ID", "")
        request.request_id = given if REQUEST_ID.match(given) else uuid.uuid4().hex[:16]
        started = time.monotonic()
        response = self.get_response(request)
        elapsed = time.monotonic() - started
        if elapsed > SLOW_SECONDS:
            logger.warning(
                "Slow request %s %s took %.1fs (%s)",
                request.method,
                request.path,
                elapsed,
                request.request_id,
            )
        response["X-Request-ID"] = request.request_id
        return response


class OriginKeyMiddleware:
    # With ORIGIN_KEY set, the API answers only requests the Cloudflare Worker passed on: the
    # Worker adds the key, so someone who finds the server's own address cannot go around it
    # (and around what the Worker adds, such as the person's address in X-Client-IP)
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        expected = settings.ORIGIN_KEY
        if expected and request.path.startswith("/api/") and request.path not in OPEN_PATHS:
            given = request.headers.get("X-Origin-Key", "")
            if not hmac.compare_digest(given.encode(), expected.encode()):
                return JsonResponse({"detail": "Open the app at its own address."}, status=403)
        return self.get_response(request)


# Nothing the API sends is a page: a report, converted web page or picture opened straight
# from its address runs no scripts, loads nothing and cannot be framed
API_POLICY = "default-src 'none'; frame-ancestors 'none'; sandbox"


class ApiPolicyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path.startswith("/api/"):
            response.setdefault("Content-Security-Policy", API_POLICY)
        return response
