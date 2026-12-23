"""Typed exceptions for the EdgeFetch Python client."""

from __future__ import annotations

from typing import Any


class EdgeFetchError(Exception):
    """Base error raised for EdgeFetch Hub API errors (e.g. invalid_url, 422, 503)."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.retryable = retryable
        self.details = dict(details) if details else {}


class EdgeFetchConnectionError(EdgeFetchError):
    """Raised when the EdgeFetch Hub cannot be reached or experiences a transport failure."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = "connection_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status=status,
            code=code,
            retryable=True,
            details=details,
        )


class EdgeFetchAuthError(EdgeFetchError):
    """Raised on HTTP 401 unauthorized or HTTP 403 insufficient_scope."""

    def __init__(
        self,
        message: str,
        *,
        status: int = 401,
        code: str | None = "unauthorized",
        required_scope: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status=status,
            code=code,
            retryable=False,
            details=details,
        )
        self.required_scope = required_scope


class EdgeFetchRateLimitError(EdgeFetchError):
    """Raised on HTTP 429 rate-limited responses."""

    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
        code: str | None = "rate_limited",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            status=429,
            code=code,
            retryable=True,
            details=details,
        )
        self.retry_after = retry_after
