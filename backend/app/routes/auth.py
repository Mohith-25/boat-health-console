from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import create_token, current_user, verify_password
from ..db import get_db
from ..models import User
from ..schemas import LoginIn, LoginOut
from ..services import audit

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == body.username))
    if user is None or not verify_password(body.password, user.password_hash):
        audit.record(db, user, "login", None, "failed", username=body.username)
        db.commit()
        # Same message either way, so the API does not reveal which usernames exist.
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong username or password.")
    audit.record(db, user, "login", None, "allowed")
    db.commit()
    return LoginOut(access_token=create_token(user), username=user.username, role=user.role)


@router.get("/me")
def me(user: User = Depends(current_user)):
    return {"id": user.id, "username": user.username, "role": user.role}
