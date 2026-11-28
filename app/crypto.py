import json
from cryptography.fernet import Fernet
from .config import DATA_DIR, FACE_DATA_KEY


def _load_key() -> bytes:
    if FACE_DATA_KEY:
        return FACE_DATA_KEY.encode()
    key_file = DATA_DIR / ".face_key"
    if key_file.exists():
        return key_file.read_bytes()
    key = Fernet.generate_key()
    key_file.write_bytes(key)
    return key


_fernet = Fernet(_load_key())


def encrypt_vec(vec) -> str:
    """List of numbers -> encrypted text safe to store in the database."""
    return _fernet.encrypt(json.dumps([float(x) for x in vec]).encode()).decode()


def decrypt_vec(token: str) -> list:
    return json.loads(_fernet.decrypt(token.encode()))
