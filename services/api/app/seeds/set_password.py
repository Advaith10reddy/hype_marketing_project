"""Set or reset one user's sign-in password.

The tool an operator reaches for after `alembic upgrade head` on an existing database, where every
`users` row predates password authentication and therefore has no hash.

    # Prompts, so the password never reaches the shell history or the process list
    python -m app.seeds.set_password --email admin@example.com

    # Non-interactive (CI, a provisioning script): env only, never an argument
    NEW_PASSWORD='...' python -m app.seeds.set_password --email admin@example.com --from-env

It deliberately cannot create a user. Provisioning an account is an administrative act with a role and
an organization attached; this only gives an existing account a way in.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import os
import sys

from sqlalchemy import select

from app.core.db import get_sessionmaker
from app.core.logging import configure_logging
from app.core.passwords import MIN_PASSWORD_LENGTH, hash_password
from app.models import User

logger = logging.getLogger("app.seed")

ENV_VAR = "NEW_PASSWORD"


def _read_password(from_env: bool) -> str:
    if from_env:
        password = os.getenv(ENV_VAR, "")
        if not password:
            raise SystemExit(f"--from-env was given but {ENV_VAR} is empty")
        return password

    if not sys.stdin.isatty():
        raise SystemExit(f"No terminal to prompt on. Use --from-env with {ENV_VAR} set.")

    password = getpass.getpass("New password: ")
    if password != getpass.getpass("Confirm password: "):
        raise SystemExit("The two entries did not match")
    return password


async def set_password(email: str, password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")

    async with get_sessionmaker()() as session:
        user = (
            await session.execute(select(User).where(User.email == email.strip().lower()))
        ).scalar_one_or_none()
        if user is None:
            raise SystemExit(f"No user with the email {email.strip().lower()}")

        user.password_hash = hash_password(password)
        await session.commit()

    logger.info("password_set", extra={"email": email.strip().lower()})
    print(f"Password set for {email.strip().lower()}")


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description="Set a PourCast user's password")
    parser.add_argument("--email", required=True)
    parser.add_argument(
        "--from-env",
        action="store_true",
        help=f"Read the password from ${ENV_VAR} instead of prompting.",
    )
    args = parser.parse_args()
    asyncio.run(set_password(args.email, _read_password(args.from_env)))


if __name__ == "__main__":
    main()
