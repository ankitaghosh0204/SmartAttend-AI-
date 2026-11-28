"""Enrollment requests made at the camera. A new person is NOT recognised until a manager approves."""
from . import db
from .crypto import encrypt_vec


def code_exists(code: str) -> bool:
    with db.conn() as c:
        return c.execute("SELECT 1 FROM employees WHERE lower(emp_code)=lower(?)", (code,)).fetchone() is not None


def save_request(code, name, email, site, template):
    """Stores the person as inactive (active=0) with an encrypted face template."""
    now = db.now_iso()
    with db.conn() as c:
        c.execute(
            "INSERT INTO employees(emp_code,name,email,client_site,consent,consent_at,encoding,active,joined_on) "
            "VALUES(?,?,?,?,1,?,?,0,?)",
            (code, name, email, site, now, encrypt_vec(template), now[:10]))
    db.audit("kiosk", "enrollment_requested", f"{code} {name}")


def pending_requests():
    with db.conn() as c:
        rows = c.execute(
            "SELECT id, emp_code, name, email, client_site, consent_at FROM employees "
            "WHERE active=0 AND consent=1 AND encoding IS NOT NULL ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def approve(emp_id) -> bool:
    today = db.now_iso()[:10]
    with db.conn() as c:
        ok = c.execute("UPDATE employees SET active=1, joined_on=? WHERE id=? AND active=0",
                       (today, emp_id)).rowcount == 1
    if ok:
        db.audit("manager", "enrollment_approved", f"employee id {emp_id}")
    return ok


def reject(emp_id) -> bool:
    """Deletes the request and the face template with it."""
    with db.conn() as c:
        ok = c.execute("DELETE FROM employees WHERE id=? AND active=0", (emp_id,)).rowcount == 1
    if ok:
        db.audit("manager", "enrollment_rejected", f"employee id {emp_id}")
    return ok