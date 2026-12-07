"""The single API error envelope (docs/spec/README.md §6)."""

from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


class BusinessRule(APIException):
    """A 422 business-rule failure: stable snake_case code plus a human message."""

    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY

    def __init__(self, code: str, message: str, fields: dict | None = None):
        self.code = code
        self.message = message
        self.fields = fields
        super().__init__(detail=message)


def _code_for(exc) -> str:
    return getattr(exc, "code", None) or getattr(exc, "default_code", "error")


def exception_handler(exc, context):
    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    fields = None
    if isinstance(exc, ValidationError) and isinstance(exc.detail, dict):
        fields = {k: str(v[0]) if isinstance(v, list) else str(v) for k, v in exc.detail.items()}
        code = "validation_error"
        message = "The request is invalid."
    elif isinstance(exc, BusinessRule):
        code, message, fields = exc.code, exc.message, exc.fields
    elif isinstance(exc, PermissionDenied):
        code, message = "permission_denied", "You are not allowed to do that."
    else:
        code = _code_for(exc)
        message = str(getattr(exc, "detail", "Error"))
    error: dict[str, object] = {"code": code, "message": message}
    if fields:
        error["fields"] = fields
    return Response({"error": error}, status=response.status_code)
