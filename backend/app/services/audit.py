"""Audit log: who did what, including refused attempts."""
from sqlalchemy.orm import Session

from ..models import AuditLog, User


def record(db: Session, user: User | None, action: str, target: str | None,
           outcome: str, details: dict | None = None, username: str | None = None) -> None:
    db.add(AuditLog(
        user_id=user.id if user else None,
        username=user.username if user else username,
        action=action, target=target, outcome=outcome, details=details or {},
    ))
