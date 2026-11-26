from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class TokenEncryptionError(Exception):
    """Raised when token encryption or decryption cannot be performed safely."""


def _get_fernet() -> Fernet:
    raw_key = getattr(settings, "GITHUB_TOKEN_ENCRYPTION_KEY", "") or ""
    key = raw_key.strip() if isinstance(raw_key, str) else raw_key
    if not key:
        raise TokenEncryptionError("GitHub token encryption key is not configured.")
    try:
        key_bytes = key.encode("utf-8") if isinstance(key, str) else key
        return Fernet(key_bytes)
    except (ValueError, TypeError) as exc:
        raise TokenEncryptionError("GitHub token encryption key is invalid.") from exc


def encrypt_token(plaintext: str) -> str:
    """Encrypt a GitHub personal access token using Fernet."""
    if not isinstance(plaintext, str) or not plaintext.strip():
        raise TokenEncryptionError("GitHub token must be a non-empty string.")
    fernet = _get_fernet()
    token_bytes = plaintext.strip().encode("utf-8")
    return fernet.encrypt(token_bytes).decode("utf-8")


def decrypt_token(ciphertext: str) -> str:
    """Decrypt a stored GitHub token using Fernet."""
    if not isinstance(ciphertext, str) or not ciphertext.strip():
        raise TokenEncryptionError("No encrypted GitHub token is stored.")
    fernet = _get_fernet()
    try:
        decrypted = fernet.decrypt(ciphertext.strip().encode("utf-8"))
    except InvalidToken as exc:
        raise TokenEncryptionError("Stored GitHub token could not be decrypted.") from exc
    return decrypted.decode("utf-8")


def get_token_last4(plaintext: str) -> str:
    """Return the last 4 characters of a token for safe display."""
    cleaned = (plaintext or "").strip()
    return cleaned[-4:] if len(cleaned) >= 4 else cleaned
