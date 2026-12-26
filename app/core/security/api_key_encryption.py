"""Encryption of stored provider keys, with key rotation."""


from cryptography.fernet import Fernet, MultiFernet

from app.core.settings import settings


def _get_fernet() -> MultiFernet:
    """Build a MultiFernet from comma-separated keys.

    The first key is used for encryption; all keys are tried for
    decryption.  This enables zero-downtime key rotation.
    """
    raw = settings.MASTER_ENCRYPTION_KEYS
    if not raw:
        raise RuntimeError("MASTER_ENCRYPTION_KEYS is not set")
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    if not keys:
        raise RuntimeError("MASTER_ENCRYPTION_KEYS contains no valid keys")
    fernets = [Fernet(k.encode() if isinstance(k, str) else k) for k in keys]
    return MultiFernet(fernets)


def encrypt_api_key(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_api_key(ciphertext: str) -> str:
    return _get_fernet().decrypt(ciphertext.encode()).decode()
 