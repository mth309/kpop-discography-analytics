"""Google OAuth 2.0 single-user authentication gate for Cloud Run deployments."""

import os
import secrets
from typing import Set

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware

_PUBLIC_PATHS: Set[str] = {"/login", "/auth/callback", "/logout", "/healthz", "/favicon.ico"}


def configure_google_auth(app: FastAPI) -> None:
    """Attaches Google OAuth 2.0 login and session gating when GOOGLE_CLIENT_ID is set.

    When GOOGLE_CLIENT_ID is unset (local dev / unit tests), only /healthz is added
    and all routes remain open—unless running in Cloud Run (K_SERVICE set), which
    fails closed on startup so unauthenticated containers cannot boot.
    """

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"status": "ok"}

    client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    allowed_email = os.environ.get("ALLOWED_EMAIL", "").strip().casefold()

    if not client_id:
        if os.environ.get("K_SERVICE", "").strip():
            raise RuntimeError(
                "GOOGLE_CLIENT_ID must be set when running on Cloud Run (K_SERVICE is set)."
            )
        return

    from authlib.integrations.starlette_client import OAuth
    from starlette.middleware.sessions import SessionMiddleware

    if not client_secret or not allowed_email:
        raise RuntimeError(
            "GOOGLE_CLIENT_SECRET and ALLOWED_EMAIL must be set when GOOGLE_CLIENT_ID is configured."
        )

    session_secret = os.environ.get("SESSION_SECRET", "").strip() or secrets.token_urlsafe(32)
    oauth = OAuth()
    oauth.register(
        name="google",
        client_id=client_id,
        client_secret=client_secret,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email"},
    )

    @app.get("/login", include_in_schema=False)
    async def login(request: Request):
        redirect_uri = str(request.url_for("auth_callback"))
        return await oauth.google.authorize_redirect(request, redirect_uri)

    @app.get("/auth/callback", name="auth_callback", include_in_schema=False)
    async def auth_callback(request: Request):
        token = await oauth.google.authorize_access_token(request)
        user_info = token.get("userinfo") or {}
        email = str(user_info.get("email", "")).strip().casefold()
        if not user_info.get("email_verified") or email != allowed_email:
            request.session.clear()
            return HTMLResponse(
                "<h3>Access Denied</h3><p>This Google account is not authorized.</p>",
                status_code=403,
            )
        request.session["user_email"] = email
        return RedirectResponse(url="/", status_code=302)

    @app.get("/logout", include_in_schema=False)
    def logout(request: Request):
        request.session.clear()
        return RedirectResponse(url="/login", status_code=302)

    class _AuthGateMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            path = request.url.path
            if path in _PUBLIC_PATHS or path.startswith("/static/"):
                return await call_next(request)

            if request.session.get("user_email") != allowed_email:
                if path.startswith("/api/"):
                    return JSONResponse({"detail": "Authentication required"}, status_code=401)
                return RedirectResponse(url="/login", status_code=302)

            return await call_next(request)

    # Starlette wraps middlewares LIFO: SessionMiddleware added last runs first.
    app.add_middleware(_AuthGateMiddleware)
    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        https_only=os.environ.get("SESSION_HTTPS_ONLY", "1") == "1",
        same_site="lax",
        max_age=30 * 24 * 3600,
    )
