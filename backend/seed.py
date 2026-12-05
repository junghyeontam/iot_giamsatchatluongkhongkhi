"""CLI utility to seed initial users (admin/viewer) with bcrypt hashes.

Passwords are provided via CLI arguments or interactive prompt; never hardcoded.
Usage:
    python seed.py --username admin --role admin
"""

import argparse
import getpass
import sys

from src.api.auth import hash_password
from src.config import load_settings
from src.data import repository as repo
from src.data.db import Database, build_engine
from src.health import SystemHealth


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an AirGuard IoT user in SQL Server.")
    parser.add_argument("--username", required=True, help="Username (e.g., admin or viewer)")
    parser.add_argument("--role", required=True, choices=["admin", "viewer"], help="User role")
    parser.add_argument("--password", help="Password (omit to enter interactively)")
    args = parser.parse_args()

    password = args.password or getpass.getpass(f"Password for '{args.username}': ")
    if len(password) < 6:
        print("Error: password must be at least 6 characters.", file=sys.stderr)
        return 1

    cfg = load_settings()
    db = Database(build_engine(cfg.db_conn), SystemHealth())
    pw_hash = hash_password(password)

    def _tx(session):
        existing = repo.get_user_by_username(session, args.username)
        if existing is not None:
            existing.password_hash = pw_hash
            existing.role = args.role
            return "updated"
        repo.create_user(session, args.username, pw_hash, args.role)
        return "created"

    action = db.run_once(_tx)
    print(f"User '{args.username}' ({args.role}) {action} successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
