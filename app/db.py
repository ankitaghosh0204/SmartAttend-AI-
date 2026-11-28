import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

from .config import DB_PATH, GRACE_MINUTES, OFFICE_START
from .crypto import decrypt_vec, encrypt_vec

SCHEMA = """
CREATE TABLE IF NOT EXISTS employees(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  emp_code TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  email TEXT NOT NULL,
  client_site TEXT DEFAULT 'Head Office',
  consent INTEGER NOT NULL DEFAULT 0,
  consent_at TEXT,
  encoding TEXT,
  active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS attendance(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id INTEGER NOT NULL REFERENCES employees(id),
  day TEXT NOT NULL,
  check_in TEXT NOT NULL,
  status TEXT NOT NULL,
  confidence REAL,
  UNIQUE(employee_id, day)
);
CREATE TABLE IF NOT EXISTS leave(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  employee_id INTEGER NOT NULL REFERENCES employees(id),
  start_day TEXT NOT NULL,
  end_day TEXT NOT NULL,
  reason TEXT,
  status TEXT NOT NULL DEFAULT 'approved'
);
CREATE TABLE IF NOT EXISTS spoof_attempts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  employee_id INTEGER,
  note TEXT
);
CREATE TABLE IF NOT EXISTS agent_actions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  day TEXT NOT NULL,
  employee_id INTEGER,
  action_type TEXT NOT NULL,
  severity TEXT NOT NULL,
  subject TEXT,
  body TEXT,
  reason TEXT,
  status TEXT NOT NULL,
  decided_at TEXT
);
CREATE TABLE IF NOT EXISTS emails(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  to_addr TEXT NOT NULL,
  subject TEXT,
  body TEXT,
  delivered INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  actor TEXT,
  event TEXT,
  detail TEXT
);
"""


# ---------- basics ----------
def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init_db():
    with conn() as c:
        c.executescript(SCHEMA)
        try:
            c.execute("ALTER TABLE employees ADD COLUMN joined_on TEXT")
        except sqlite3.OperationalError:
            pass                                  # column already exists
        # anyone without a join date counts from the day they gave consent (or today)
        c.execute("UPDATE employees SET joined_on = substr(COALESCE(consent_at, ?), 1, 10) "
                  "WHERE joined_on IS NULL", (now_iso(),))


def audit(actor: str, event: str, detail: str = ""):
    with conn() as c:
        c.execute("INSERT INTO audit_log(ts,actor,event,detail) VALUES(?,?,?,?)",
                  (now_iso(), actor, event, detail))


# ---------- employees ----------
def upsert_employee(emp_code, name, email, client_site="Head Office", consent=False,
                    encoding=None, joined_on=None):
    """Insert a new employee, or update the existing one with the same emp_code."""
    enc = encrypt_vec(encoding) if encoding is not None else None
    joined = joined_on or datetime.now().date().isoformat()
    with conn() as c:
        c.execute(
            """INSERT INTO employees(emp_code,name,email,client_site,consent,consent_at,encoding,joined_on)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(emp_code) DO UPDATE SET
                 name=excluded.name, email=excluded.email, client_site=excluded.client_site,
                 consent=excluded.consent,
                 consent_at=COALESCE(excluded.consent_at, employees.consent_at),
                 encoding=COALESCE(excluded.encoding, employees.encoding),
                 joined_on=COALESCE(employees.joined_on, excluded.joined_on)""",
            (emp_code, name, email, client_site, int(consent),
             now_iso() if consent else None, enc, joined))
    audit("system", "employee_saved", f"{emp_code} consent={consent}")


def list_employees():
    with conn() as c:
        rows = c.execute("SELECT emp_code, name, email, client_site, consent, consent_at, "
                         "(encoding IS NOT NULL) AS face_enrolled FROM employees").fetchall()
    return [dict(r) for r in rows]


def employees_with_encodings():
    """Only people who gave consent AND have a face template."""
    with conn() as c:
        rows = c.execute(
            "SELECT id, emp_code, name, encoding FROM employees "
            "WHERE consent=1 AND active=1 AND encoding IS NOT NULL").fetchall()
    return [dict(id=r["id"], emp_code=r["emp_code"], name=r["name"],
                 vec=decrypt_vec(r["encoding"])) for r in rows]


# ---------- attendance ----------
def mark_attendance(employee_id: int, confidence: float):
    """Returns (status, created). Only the first check-in of the day counts."""
    now = datetime.now()
    h, m = map(int, OFFICE_START.split(":"))
    cutoff = now.replace(hour=h, minute=m, second=0, microsecond=0) + timedelta(minutes=GRACE_MINUTES)
    status = "late" if now > cutoff else "present"
    with conn() as c:
        cur = c.execute(
            "INSERT OR IGNORE INTO attendance(employee_id,day,check_in,status,confidence) "
            "VALUES(?,?,?,?,?)",
            (employee_id, now.date().isoformat(), now.isoformat(timespec="seconds"),
             status, confidence))
        created = cur.rowcount == 1
    return status, created


def today_status() -> dict:
    """{employee_id: 'present' or 'late'} for everyone marked today."""
    today = datetime.now().date().isoformat()
    with conn() as c:
        rows = c.execute("SELECT employee_id, status FROM attendance WHERE day=?", (today,)).fetchall()
    return {r["employee_id"]: r["status"] for r in rows}


def marked_today_ids() -> set:
    return set(today_status().keys())


def attendance_rows():
    """For checking results while testing."""
    with conn() as c:
        rows = c.execute(
            "SELECT e.name, a.day, a.check_in, a.status, ROUND(a.confidence,2) AS confidence "
            "FROM attendance a JOIN employees e ON e.id=a.employee_id "
            "ORDER BY a.check_in DESC").fetchall()
    return [dict(r) for r in rows]


def clear_attendance():
    """Testing helper: wipes all attendance so you can try again."""
    with conn() as c:
        c.execute("DELETE FROM attendance")


# ---------- spoof attempts ----------
def log_spoof(note: str, employee_id=None):
    with conn() as c:
        c.execute("INSERT INTO spoof_attempts(ts,employee_id,note) VALUES(?,?,?)",
                  (now_iso(), employee_id, note))


def spoof_rows():
    with conn() as c:
        rows = c.execute(
            "SELECT s.ts, COALESCE(e.name,'unknown') AS claimed_identity, s.note "
            "FROM spoof_attempts s LEFT JOIN employees e ON e.id=s.employee_id "
            "ORDER BY s.ts DESC").fetchall()
    return [dict(r) for r in rows]