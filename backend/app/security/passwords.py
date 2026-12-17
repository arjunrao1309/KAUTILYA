"""Password hashing (Argon2id) and the password policy."""
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LENGTH = 10
MAX_LENGTH = 128

_hasher = PasswordHasher()

# A real hash used to keep login timing the same when the email address is unknown.
DUMMY_HASH = _hasher.hash("kautilya-timing-equaliser")

# Deliberately small: the length rule does most of the work. Entries are lower-case.
_COMMON = {
    "password123", "password1234", "password@123", "passw0rd123", "p@ssword123",
    "1234567890", "12345678910", "0123456789", "123456789012", "1q2w3e4r5t",
    "qwertyuiop", "qwerty12345", "abcdefghij", "iloveindia", "iloveyou12",
    "welcome123", "welcome@123", "letmein1234", "changeme123", "administrator",
    "kautilya123", "kautilya@123", "india@12345", "india12345",
}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    return _hasher.check_needs_rehash(stored_hash)


def password_problems(password: str, email: str = "") -> list[str]:
    """Human-readable reasons a password is not acceptable (empty list = acceptable)."""
    problems: list[str] = []
    if len(password) < MIN_LENGTH:
        problems.append(f"Use at least {MIN_LENGTH} characters.")
    if len(password) > MAX_LENGTH:
        problems.append(f"Use at most {MAX_LENGTH} characters.")
    if password.lower() in _COMMON:
        problems.append("That password is too common. Choose something less guessable.")
    if len(set(password)) < 5:
        problems.append("Use a greater variety of characters.")
    local = email.split("@", 1)[0].lower()
    if len(local) >= 4 and local in password.lower():
        problems.append("Do not include your email address in your password.")
    return problems
