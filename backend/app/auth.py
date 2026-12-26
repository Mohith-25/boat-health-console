"""Password hashing, login tokens and role checks.

Roles are checked here, on the server. The dashboard also hides buttons a
viewer cannot use, but hiding a button is not security: every protected
route depends on require_role(), which looks
the user up in the database, so a role claimed inside a token is never trusted.
"""
import hashlib
import hmac
import secrets
import time

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import User

_ITERATIONS = 200_000
_bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt, expected = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


def create_token(user: User) -> str:
    now = int(time.time())
    payload = {"sub": str(user.id), "username": user.username, "role": user.role,
               "iat": now, "exp": now + settings.jwt_ttl_minutes * 60}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> dict:
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"],
                            options={"require": ["exp", "iat", "sub"]})
        int(claims["sub"])
        return claims
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your session has expired. Log in again.")
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid login token.")


def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    if creds is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Not logged in. Get a token from POST /auth/login and send it as 'Authorization: Bearer <token>'.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    claims = decode_token(creds.credentials)
    # Look the user up again so a deleted account or changed role takes effect immediately,
    # instead of trusting the role baked into an old token.
    user = db.get(User, int(claims["sub"]))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This account no longer exists.")
    return user


def require_role(*roles: str):
    def checker(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> User:
        if user.role not in roles:
            from .services.audit import record

            record(db, user, action=f"{request.method} {request.url.path}", target=request.url.path,
                   outcome="denied", details={"role": user.role, "required": list(roles)})
            db.commit()
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Your role '{user.role}' cannot do this. Required role: {' or '.join(roles)}.",
            )
        return user

    return checker
