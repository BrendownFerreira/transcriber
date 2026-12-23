"""Lets a browser use the API key: the page trades it for a cookie that scripts cannot read."""

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from ..core.errors import AppError
from ..core.security import SESSION_COOKIE, same, session_token

router = APIRouter()


class Session(BaseModel):
    key: str = Field(max_length=1024)


@router.post("/session", status_code=204)
def open_session(body: Session, request: Request, response: Response):
    key = request.app.state.store.settings.api_key
    if not key:
        return
    if not same(body.key.strip(), key):
        raise AppError("wrong_key", "This is not the key; check API_KEY on the server.", 401)
    response.set_cookie(
        SESSION_COOKIE,
        session_token(key),
        max_age=365 * 24 * 60 * 60,
        path="/api/",
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )


@router.delete("/session", status_code=204)
def close_session(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/api/", httponly=True, samesite="strict")
