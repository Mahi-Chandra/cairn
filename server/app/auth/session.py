"""Signed cookie session management, login rotation, and CSRF token verification."""

import secrets
import uuid

from fastapi import HTTPException, Request

SESSION_COOKIE_NAME = "cairn_session"
SESSION_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
SESSION_USER_ID_KEY = "user_id"
SESSION_CSRF_KEY = "csrf_token"


def get_session_user_id(request: Request) -> uuid.UUID | None:
    """Return the signed-in user's UUID from the cookie session, or None when unauthenticated."""
    raw_user_id = request.session.get(SESSION_USER_ID_KEY)
    if not isinstance(raw_user_id, str) or not raw_user_id:
        return None
    try:
        return uuid.UUID(raw_user_id)
    except ValueError:
        return None


def rotate_login_session(request: Request, user_id: uuid.UUID) -> str:
    """Clear any prior session data, store only user_id, and mint a fresh CSRF token."""
    request.session.clear()
    request.session[SESSION_USER_ID_KEY] = str(user_id)
    csrf_token = secrets.token_urlsafe(32)
    request.session[SESSION_CSRF_KEY] = csrf_token
    return csrf_token


def clear_session(request: Request) -> None:
    """Clear all keys from the current cookie session."""
    request.session.clear()


def get_or_create_csrf_token(request: Request) -> str:
    """Return the session's random CSRF token, generating and storing one if absent."""
    token = request.session.get(SESSION_CSRF_KEY)
    if isinstance(token, str) and len(token) >= 16:
        return token
    fresh = secrets.token_urlsafe(32)
    request.session[SESSION_CSRF_KEY] = fresh
    return fresh


def verify_csrf_token(request: Request, submitted_token: str | None) -> None:
    """Validate a submitted CSRF token against the session token using constant-time compare."""
    expected = request.session.get(SESSION_CSRF_KEY)
    if (
        not isinstance(expected, str)
        or not expected
        or not isinstance(submitted_token, str)
        or not submitted_token
        or not secrets.compare_digest(expected, submitted_token)
    ):
        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token.")
