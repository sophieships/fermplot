"""Password hashes cached by suite password for authenticated integration fixtures."""

from functools import cache

from app.core.passwords import hash_password


@cache
def suite_password_hash(password: str) -> str:
    return hash_password(password)
