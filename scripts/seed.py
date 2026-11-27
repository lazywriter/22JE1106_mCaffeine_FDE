"""Create tables and the four test users in whatever DATABASE_URL points at.

    python -m scripts.seed

Uses SEED_USER_PASSWORD from the environment / .env. Safe to run repeatedly.
(The app also does this on startup when SEED_USER_PASSWORD is set on the host.)
"""
from app.config import get_settings
from app.db import init_db, session_scope
from app.logging_setup import setup_logging
from app.seed import seed_users

if __name__ == "__main__":
    setup_logging("INFO")
    settings = get_settings()
    init_db()
    with session_scope() as db:
        created = seed_users(db, settings.seed_user_password)
    print("created:", ", ".join(created) if created else "nothing (users already exist)")
