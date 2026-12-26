"""Create tables and load demo data (sensor catalogue and the two test logins)."""
import logging
import time

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from . import db as dbmod
from .auth import hash_password
from .config import settings
from .health.rules import RULES
from .models import Sensor, User

log = logging.getLogger("seed")

DEMO_USERS = [("viewer", "viewer123", "viewer"), ("operator", "operator123", "operator")]


def init_db(retries: int = 30) -> None:
    for attempt in range(1, retries + 1):
        try:
            dbmod.Base.metadata.create_all(dbmod.engine)
            break
        except OperationalError as exc:
            if attempt == retries:
                raise
            log.warning("database not ready (%s), retry %d/%d", type(exc).__name__, attempt, retries)
            time.sleep(1)

    with dbmod.session_scope() as s:
        for rule in RULES.values():
            if s.get(Sensor, rule.sensor_id) is None:
                s.add(Sensor(id=rule.sensor_id, name=rule.name, expected_hz=rule.expected_hz, unit=rule.unit))
        if settings.seed_demo_users:
            for username, password, role in DEMO_USERS:
                if s.scalar(select(User).where(User.username == username)) is None:
                    s.add(User(username=username, password_hash=hash_password(password), role=role))
                    log.info("created demo user %s (%s)", username, role)
