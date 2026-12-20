"""Password hashing with Argon2id and password policy."""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()

# A real deployment would also check a breached-password list (e.g. k-anonymity API).
_COMMON = {"password", "password1", "12345678", "123456789", "qwerty123", "letmein123", "iloveyou1"}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_problems(password: str, email: str = "") -> list[str]:
    problems = []
    if len(password) < 10:
        problems.append("Use at least 10 characters.")
    if len(password) > 256:
        problems.append("Use at most 256 characters.")
    if password.lower() in _COMMON:
        problems.append("This password is too common.")
    if email and email.split("@")[0].lower() in password.lower() and len(email.split("@")[0]) >= 4:
        problems.append("Do not include your email name in the password.")
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        problems.append("Mix letters and numbers.")
    return problems


# Pre-computed hash used to equalize timing when the user does not exist.
DUMMY_HASH = _hasher.hash("timing-equalizer-not-a-real-password")
