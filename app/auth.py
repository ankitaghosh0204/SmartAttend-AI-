"""Who is using the dashboard: a manager (one password) or an employee (code + personal PIN)."""
import hashlib
import hmac
import os
import secrets
import sqlite3

from . import db
from .config import MANAGER_PASSWORD


def _ensure():
    """Adds the PIN column to an existing database the first time it is needed."""
    with db.conn() as c:
        try:
            c.execute("ALTER TABLE employees ADD COLUMN pin_hash TEXT")
        except sqlite3.OperationalError:
            pass                                    # already there


def _hash(pin: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 120_000).hex()


def set_pin(emp_code: str):
    """Gives the employee a new random 6-digit PIN and returns it (None if there is no such employee).
    Only a salted hash is stored, so nobody can read a PIN back later."""
    _ensure()
    pin = f"{secrets.randbelow(1_000_000):06d}"
    salt = os.urandom(16)
    stored = salt.hex() + ":" + _hash(pin, salt)
    with db.conn() as c:
        done = c.execute("UPDATE employees SET pin_hash=? WHERE lower(emp_code)=lower(?) AND active=1",
                         (stored, (emp_code or "").strip())).rowcount == 1
    if not done:
        return None
    db.audit("manager", "pin_reset", emp_code)
    return pin


def login_employee(emp_code: str, pin: str):
    """The employee (a dict) if the code and PIN match, otherwise None."""
    _ensure()
    with db.conn() as c:
        row = c.execute("SELECT id, emp_code, name, email, pin_hash FROM employees "
                        "WHERE lower(emp_code)=lower(?) AND active=1", ((emp_code or "").strip(),)).fetchone()
    if not row or not row["pin_hash"]:
        return None
    salt_hex, good = row["pin_hash"].split(":")
    if hmac.compare_digest(_hash((pin or "").strip(), bytes.fromhex(salt_hex)), good):
        return dict(id=row["id"], emp_code=row["emp_code"], name=row["name"], email=row["email"])
    return None


def manager_login_enabled() -> bool:
    return bool(MANAGER_PASSWORD)


def login_manager(password: str) -> bool:
    return manager_login_enabled() and hmac.compare_digest((password or "").encode(), MANAGER_PASSWORD.encode())