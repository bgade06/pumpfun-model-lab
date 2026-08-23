"""Consistent API failure and empty-state rendering."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

import streamlit as st

if TYPE_CHECKING:
    from api_client import ApiError, ApiResult


def render_api_error(error: ApiError, context: str = "Request") -> None:
    """Render a useful error without collapsing HTTP failures into empty data."""

    status = f" (HTTP {error.status_code})" if error.status_code is not None else ""
    retry = " You can retry this request." if error.retryable else ""
    st.error(f"{context} failed{status}: {error.message}.{retry}")
    issues = _issue_lines(error.detail)
    if issues:
        st.caption(" · ".join(issues))


def render_empty_state(message: str) -> None:
    """Render an intentional absence separately from a failed request."""

    st.info(message)


def render_result_state(
    result: ApiResult[Any],
    *,
    context: str,
    empty_message: str,
) -> bool:
    """Return true only when a result contains data ready for its page."""

    if not result.ok:
        if result.error is not None:
            render_api_error(result.error, context=context)
        return False
    if _empty(result.data):
        render_empty_state(empty_message)
        return False
    return True


def _empty(value: Any) -> bool:
    return value is None or (
        isinstance(value, (Mapping, Sequence))
        and not isinstance(value, (str, bytes, bytearray))
        and len(value) == 0
    )


def _issue_lines(detail: Any) -> list[str]:
    if isinstance(detail, Mapping):
        issues = detail.get("issues")
        if not isinstance(issues, list):
            return []
    elif isinstance(detail, list):
        issues = detail
    else:
        return []
    lines = []
    for issue in issues[:5]:
        if not isinstance(issue, Mapping):
            continue
        field = issue.get("field") or issue.get("loc")
        if isinstance(field, (list, tuple)):
            field = ".".join(str(item) for item in field if item != "body")
        message = issue.get("message") or issue.get("msg") or issue.get("code")
        if message:
            lines.append(f"{field}: {message}" if field else str(message))
    return lines
