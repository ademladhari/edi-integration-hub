"""A simple login, meant for this demonstration only.

One user and one API key, both from .env. A real installation would use the company's own login
(OpenID Connect) with separate accounts and rights, and would only be reachable over HTTPS.
"""

import asyncio
import hashlib
import hmac
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from hub_api.settings import ApiSettings

COOKIE = "hub_session"
LIFETIME = 12 * 60 * 60  # seconds

router = APIRouter(prefix="/api", tags=["login"])


class Login(BaseModel):
    username: str
    password: str


class User(BaseModel):
    name: str


def _settings(request: Request) -> ApiSettings:
    settings: ApiSettings = request.app.state.settings
    return settings


def _same(given: str, expected: str) -> bool:
    """Compares in constant time, so the answer time tells nothing about the secret."""
    return hmac.compare_digest(given.encode(), expected.encode())


def _sign(text: str, settings: ApiSettings) -> str:
    # A new password or API key also ends every session.
    key = f"{settings.dashboard_password}\n{settings.api_key}".encode()
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def current_user(request: Request) -> User:
    """Who is asking. Every endpoint with data depends on this."""
    settings = _settings(request)
    if key := request.headers.get("X-API-Key"):
        if _same(key, settings.api_key):
            return User(name="api-key")
    elif cookie := request.cookies.get(COOKIE):
        expires, _, signature = cookie.partition(".")
        if _same(signature, _sign(expires, settings)) and int(expires) > time.time():
            return User(name=settings.dashboard_user)
    raise HTTPException(401, "log in, or send a valid X-API-Key")


LoggedIn = Annotated[User, Depends(current_user)]


@router.post("/login")
async def login(form: Login, request: Request, response: Response) -> User:
    settings = _settings(request)
    name_fits = _same(form.username, settings.dashboard_user)
    if not (_same(form.password, settings.dashboard_password) and name_fits):
        await asyncio.sleep(0.5)  # slows down guessing
        raise HTTPException(401, "wrong username or password")
    expires = str(int(time.time()) + LIFETIME)
    response.set_cookie(
        COOKIE,
        f"{expires}.{_sign(expires, settings)}",
        max_age=LIFETIME,
        httponly=True,  # scripts in the page can't read it
        samesite="strict",  # other websites can't use it
    )
    return User(name=settings.dashboard_user)


@router.post("/logout", status_code=204)
def logout(response: Response) -> None:
    response.delete_cookie(COOKIE)


@router.get("/me")
def me(user: LoggedIn) -> User:
    return user
