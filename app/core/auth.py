"""Authentication dependency.

⚠️ PLACEHOLDER: reads `X-User-Id` header. In production replace `get_current_user`
with your real JWT validation (decode token, verify signature/expiry, extract user id)
— the rest of the app only depends on the returned `AuthUser`.
"""

from fastapi import Header, HTTPException, status
from pydantic import BaseModel


class AuthUser(BaseModel):
    user_id: str


async def get_current_user(x_user_id: str | None = Header(default=None)) -> AuthUser:
    if not x_user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-User-Id header (replace with JWT auth in production)",
        )
    return AuthUser(user_id=x_user_id)
