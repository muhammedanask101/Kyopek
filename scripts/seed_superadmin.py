from __future__ import annotations

import argparse
import getpass

from app.db.database import init_db
from app.services.auth import seed_auth_entities, upsert_superadmin_user


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or update the platform superadmin user.")
    parser.add_argument("--email", required=True, help="Superadmin email")
    parser.add_argument("--password", help="Superadmin password. If omitted, you will be prompted.")
    parser.add_argument("--name", default="Platform Superadmin", help="Display name")
    parser.add_argument("--keep-existing-password", action="store_true", help="Do not rotate the password if the user already exists.")
    args = parser.parse_args()

    password = args.password or getpass.getpass("Superadmin password: ").strip()
    if not password:
        raise SystemExit("Password is required.")

    init_db()
    seed_auth_entities()
    user = upsert_superadmin_user(
        email=args.email,
        password=password,
        name=args.name,
        rotate_password=not args.keep_existing_password,
    )
    print(f"Seeded superadmin: {user['email']} ({user['role']})")


if __name__ == "__main__":
    main()
