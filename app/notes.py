"""Explanations for an absence: the employee tells the system why they were away."""
from datetime import date, timedelta

from . import db


def _ensure():
    with db.conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS absence_notes("
                  "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                  "employee_id INTEGER NOT NULL REFERENCES employees(id), "
                  "day TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL, "
                  "UNIQUE(employee_id, day))")


def add_note(emp_code, day, text):
    """Returns (ok, message). One explanation per day; sending again replaces the old one."""
    _ensure()
    text = (text or "").strip()
    if not text:
        return False, "Please write a short explanation."
    try:
        d = day if isinstance(day, date) else date.fromisoformat(str(day))
    except ValueError:
        return False, "That date is not valid."
    if d > date.today():
        return False, "You can only explain a day that has already started."
    if d < date.today() - timedelta(days=7):
        return False, "You can explain absences from the last 7 days."
    with db.conn() as c:
        emp = c.execute("SELECT id, name FROM employees WHERE lower(emp_code)=lower(?) AND active=1",
                        ((emp_code or "").strip(),)).fetchone()
        if not emp:
            return False, "No active employee has that code."
        if c.execute("SELECT 1 FROM attendance WHERE employee_id=? AND day=?",
                     (emp["id"], d.isoformat())).fetchone():
            return False, "You checked in that day, so there is nothing to explain."
        c.execute("INSERT INTO absence_notes(employee_id,day,note,created_at) VALUES(?,?,?,?) "
                  "ON CONFLICT(employee_id, day) DO UPDATE SET note=excluded.note, created_at=excluded.created_at",
                  (emp["id"], d.isoformat(), text[:300], db.now_iso()))
    db.audit("employee", "absence_explained", f"{emp_code} {d}")
    return True, "Thank you. Your explanation was saved and your manager can see it."


def get_note(emp_id, day):
    _ensure()
    day = day if isinstance(day, str) else day.isoformat()
    with db.conn() as c:
        row = c.execute("SELECT note FROM absence_notes WHERE employee_id=? AND day=?", (emp_id, day)).fetchone()
    return row["note"] if row else None


def my_notes(emp_code, limit=10):
    _ensure()
    with db.conn() as c:
        rows = c.execute(
            "SELECT n.day, n.note FROM absence_notes n JOIN employees e ON e.id=n.employee_id "
            "WHERE lower(e.emp_code)=lower(?) ORDER BY n.day DESC LIMIT ?",
            ((emp_code or "").strip(), limit)).fetchall()
    return [dict(r) for r in rows]