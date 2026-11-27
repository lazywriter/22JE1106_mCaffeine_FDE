"""Creates the four test users from the brief. Idempotent: existing users are left untouched.

The password comes from the SEED_USER_PASSWORD env var (never from the code).
Run:  python -m scripts.seed      (or set SEED_USER_PASSWORD on the host: the app seeds on startup)
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.models import User
from app.security import hash_password

log = logging.getLogger(__name__)

TEST_USERS = [
    # username,   display name,           creator, approver
    ("creator1", "Creator One (Ops)", True, False),
    ("creator2", "Creator Two (Ops)", True, False),
    ("approver1", "Approver One (Finance)", False, True),
    ("lead1", "Lead One (Ops + Finance)", True, True),
]


def seed_users(db: Session, password: str) -> list[str]:
    if not password:
        raise ValueError("SEED_USER_PASSWORD is empty")
    created = []
    for username, name, is_creator, is_approver in TEST_USERS:
        if db.query(User).filter(User.username == username).one_or_none():
            continue
        db.add(User(username=username, display_name=name, password_hash=hash_password(password),
                    is_creator=is_creator, is_approver=is_approver))
        created.append(username)
    db.commit()
    if created:
        log.info("seeded users: %s", ", ".join(created))
    return created
