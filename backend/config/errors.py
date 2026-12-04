import logging

from django.core.exceptions import RequestDataTooBig, SuspiciousOperation
from django.db.utils import OperationalError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.http.multipartparser import MultiPartParserError
from ninja import NinjaAPI
from ninja.errors import HttpError, ValidationError

logger = logging.getLogger("config.errors")

# Every answer the API gives is JSON with a readable `detail`, whatever went wrong: what was sent
# is described in plain words, and a failure on our side gives a reference to quote instead of
# a traceback


def _reference(request: HttpRequest) -> str:
    return getattr(request, "request_id", "") or "unknown"


def _field_name(location: list[object]) -> str | None:
    # ["body", "payload", "first_name"] names first_name; ["query", "path"] names path
    named = [part for part in location if isinstance(part, str) and part not in {"body", "payload"}]
    return named[-1] if named and named[-1] not in {"query", "path", "form", "file"} else None


def readable_validation(errors: list[dict[str, object]]) -> tuple[str, str | None]:
    # The first problem, in words, and the field it is about
    if not errors:
        return "The request was not understood.", None
    first = errors[0]
    location = list(first.get("loc") or [])
    field = _field_name(location)
    problem = str(first.get("msg") or "is not valid")
    if first.get("type") == "missing":
        problem = "is required"
    if location == ["body"] or "json" in problem.lower() or "parse" in problem.lower():
        return "The request was not valid JSON. Reload the page and try again.", None
    if field is None:
        return f"The request was not understood: {problem}.", None
    label = field.replace("_", " ").capitalize()
    return f"{label}: {problem[0].lower()}{problem[1:]}.", field


def register(api: NinjaAPI) -> None:
    @api.exception_handler(HttpError)
    def http_error(request, error: HttpError):
        message = str(error)
        # The parser's own words name the character it choked on
        if message.startswith("Cannot parse request body"):
            message = "The request was not valid JSON. Reload the page and try again."
        return api.create_response(request, {"detail": message}, status=error.status_code)

    @api.exception_handler(ValidationError)
    def invalid(request, error: ValidationError):
        # An id in the address that cannot exist is simply not found
        if any(list(item.get("loc") or [""])[0] == "path" for item in error.errors):
            return api.create_response(request, {"detail": "Not found."}, status=404)
        detail, field = readable_validation(error.errors)
        return api.create_response(request, {"detail": detail, "field": field}, status=422)

    @api.exception_handler(RequestDataTooBig)
    def too_big(request, error: RequestDataTooBig):
        return api.create_response(
            request, {"detail": "That is more than the server accepts at once."}, status=413
        )

    @api.exception_handler(MultiPartParserError)
    def broken_upload(request, error: MultiPartParserError):
        return api.create_response(
            request, {"detail": "The upload arrived incomplete. Try it again."}, status=400
        )

    @api.exception_handler(SuspiciousOperation)
    def suspicious(request, error: SuspiciousOperation):
        logger.warning("Refused a malformed request %s: %s", _reference(request), error)
        return api.create_response(request, {"detail": "The request was not valid."}, status=400)

    @api.exception_handler(OperationalError)
    def database_busy(request, error: OperationalError):
        # A query past its time limit, or the database restarting during a deploy
        logger.error("Database problem on %s (%s): %s", request.path, _reference(request), error)
        return api.create_response(
            request,
            {"detail": "The server is busy right now. Try again in a moment."},
            status=503,
        )

    @api.exception_handler(Exception)
    def unexpected(request, error: Exception):
        logger.exception(
            "Unexpected error on %s %s (%s)", request.method, request.path, _reference(request)
        )
        return api.create_response(
            request,
            {
                "detail": "Something went wrong on our side. Try again, and if it keeps "
                f"happening, tell an admin reference {_reference(request)}."
            },
            status=500,
        )


def not_found(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    # An address outside the API's routes
    return JsonResponse({"detail": "Not found."}, status=404)


def server_error(request: HttpRequest) -> HttpResponse:
    # A failure outside the API's own handlers, such as in a middleware
    return JsonResponse(
        {"detail": f"Something went wrong on our side (reference {_reference(request)})."},
        status=500,
    )


def bad_request(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    return JsonResponse({"detail": "The request was not valid."}, status=400)


def forbidden(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    return JsonResponse({"detail": "That is not allowed."}, status=403)
