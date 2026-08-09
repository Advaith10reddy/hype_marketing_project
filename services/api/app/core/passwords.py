"""Password hashing.

Argon2id, with the `argon2-cffi` defaults (memory-hard, side-channel resistant). Two rules the rest of
the codebase depends on:

* **A hash is never compared with `==`.** `verify_password` uses the library's constant-time check.
* **A missing hash still costs a hash verification.** Returning early for a user with no password (or
  no user at all) would turn login into an account-enumeration oracle measurable over the network, so
  the caller verifies against a dummy hash instead.

Stored hashes carry their own parameters, so raising the cost later is a config change plus the
`needs_rehash` path below — no migration, no flag day.
"""

from __future__ import annotations

from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

#: Longest password we will hash. Argon2 has no practical input limit, but an unbounded one lets a
#: caller spend the server's memory for us.
MAX_PASSWORD_BYTES = 1024

#: Shortest password we will accept when setting one. Deliberately modest: length rules are weak
#: security theatre next to the hash, and the real control is that these accounts are provisioned by
#: an administrator rather than self-registered.
MIN_PASSWORD_LENGTH = 12


@lru_cache(maxsize=1)
def _hasher() -> PasswordHasher:
    return PasswordHasher()


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """A real hash of a throwaway value, for the equal-work path when there is nothing to verify."""
    return _hasher().hash("password-that-is-never-valid")


class PasswordTooLongError(ValueError):
    """Raised when a candidate password exceeds `MAX_PASSWORD_BYTES`."""


def hash_password(password: str) -> str:
    _assert_length(password)
    return _hasher().hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-work check. `password_hash=None` still burns a verification before returning False."""
    # Over-length input is never a real credential, but it must not short-circuit either: fall through
    # to the dummy hash so the timing is indistinguishable from a wrong password.
    candidate = password[:MAX_PASSWORD_BYTES]
    try:
        _hasher().verify(password_hash or _dummy_hash(), candidate)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
    return password_hash is not None and len(password.encode("utf-8")) <= MAX_PASSWORD_BYTES


def needs_rehash(password_hash: str) -> bool:
    """True when the stored hash was made with weaker parameters than the current defaults."""
    try:
        return _hasher().check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def _assert_length(password: str) -> None:
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise PasswordTooLongError(f"Password exceeds {MAX_PASSWORD_BYTES} bytes")
