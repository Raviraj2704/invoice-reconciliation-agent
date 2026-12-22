"""Create a user account from the command line. There is no public signup.

Run:  python create_user.py --username ravi.raja --name "Ravi Raja" --role reviewer
"""
import argparse
import getpass
import sys

from sqlalchemy import text

from auth import ROLES, hash_password
from db import session_scope


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--username", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--role", required=True, choices=ROLES)
    args = parser.parse_args()

    username = args.username.strip().lower()
    if not username:
        sys.exit("Username cannot be empty")

    password = getpass.getpass("Password (at least 12 characters): ")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match")
    try:
        hashed = hash_password(password)
    except ValueError as err:
        sys.exit(str(err))

    with session_scope() as session:
        exists = session.execute(
            text("SELECT 1 FROM users WHERE username = :u"), {"u": username}
        ).first()
        if exists:
            sys.exit(f"User '{username}' already exists")
        session.execute(
            text("INSERT INTO users (username, full_name, password_hash, role) "
                 "VALUES (:u, :name, :h, :role)"),
            {"u": username, "name": args.name.strip(), "h": hashed, "role": args.role},
        )
    print(f"Created {args.role} account: {username}")


if __name__ == "__main__":
    main()