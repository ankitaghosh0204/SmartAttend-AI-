"""Leave requests: an employee asks, the manager decides, and approved leave is never counted as absence."""
from datetime import date, timedelta

from . import db, mailer
from .config import MANAGER_EMAIL

MAX_DAYS = 60          # longer leave is arranged with HR directly
BACKDATE_DAYS = 7      # you can report leave up to a week after it started (for example sick leave)


def _d(x) -> date:
    return x if isinstance(x, date) else date.fromisoformat(str(x))


def request_leave(emp_code, start, end, reason):
    """Returns (ok, message). The request waits as 'pending' until the manager decides."""
    emp_code = (emp_code or "").strip()
    reason = (reason or "").strip()
    if not emp_code:
        return False, "Please enter your employee code."
    try:
        s, e = _d(start), _d(end)
    except ValueError:
        return False, "Those dates are not valid."
    if e < s:
        return False, "The end date is before the start date."
    if (e - s).days + 1 > MAX_DAYS:
        return False, f"Leave longer than {MAX_DAYS} days needs to be arranged with HR directly."
    if s < date.today() - timedelta(days=BACKDATE_DAYS):
        return False, f"Leave can only be reported up to {BACKDATE_DAYS} days after it started."
    if not reason:
        return False, "Please give a short reason."
    reason = reason[:200]

    with db.conn() as c:
        emp = c.execute("SELECT id, name FROM employees WHERE lower(emp_code)=lower(?) AND active=1",
                        (emp_code,)).fetchone()
        if not emp:
            return False, "No active employee has that code."
        clash = c.execute(
            "SELECT 1 FROM leave WHERE employee_id=? AND status IN ('pending','approved') "
            "AND start_day<=? AND end_day>=?", (emp["id"], e.isoformat(), s.isoformat())).fetchone()
        if clash:
            return False, "You already have a leave request, or approved leave, in those dates."
        c.execute("INSERT INTO leave(employee_id,start_day,end_day,reason,status) VALUES(?,?,?,?,'pending')",
                  (emp["id"], s.isoformat(), e.isoformat(), reason))

    days = (e - s).days + 1
    mailer.send(MANAGER_EMAIL, f"Leave request: {emp['name']}, {s} to {e}",
                f"{emp['name']} ({emp_code.upper()}) has asked for {days} day(s) of leave, from {s} to {e}.\n"
                f"Reason: {reason}\n\nPlease approve or reject it on the dashboard under 'Leave requests'.")
    db.audit("employee", "leave_requested", f"{emp_code} {s} to {e}")
    return True, f"Request sent to your manager: {days} day(s), {s} to {e}."


def pending_requests():
    with db.conn() as c:
        rows = c.execute(
            "SELECT l.id, e.name, e.emp_code, l.start_day, l.end_day, l.reason, "
            "CAST(julianday(l.end_day) - julianday(l.start_day) + 1 AS INTEGER) AS days "
            "FROM leave l JOIN employees e ON e.id=l.employee_id "
            "WHERE l.status='pending' ORDER BY l.start_day, l.id").fetchall()
    return [dict(r) for r in rows]


def _decide(leave_id, status):
    with db.conn() as c:
        row = c.execute(
            "SELECT l.start_day, l.end_day, e.name, e.email FROM leave l "
            "JOIN employees e ON e.id=l.employee_id WHERE l.id=? AND l.status='pending'",
            (leave_id,)).fetchone()
        if not row:
            return False
        c.execute("UPDATE leave SET status=? WHERE id=?", (status, leave_id))
    first = row["name"].split()[0]
    if status == "approved":
        subject, line = "Your leave request was approved", "It has been approved. Take care, and see you when you are back."
    else:
        subject, line = "Your leave request was not approved", "It was not approved. Please speak to your manager about the dates."
    mailer.send(row["email"], subject,
                f"Hi {first},\n\nYour leave request for {row['start_day']} to {row['end_day']}: {line}\n\n"
                "SmartAttend (on behalf of HR)")
    db.audit("manager", f"leave_{status}", f"leave {leave_id} for {row['name']}")
    return True


def approve(leave_id):
    return _decide(leave_id, "approved")


def reject(leave_id):
    return _decide(leave_id, "rejected")


def my_requests(emp_code):
    with db.conn() as c:
        rows = c.execute(
            "SELECT l.start_day AS 'from', l.end_day AS 'to', l.reason, l.status FROM leave l "
            "JOIN employees e ON e.id=l.employee_id WHERE lower(e.emp_code)=lower(?) "
            "ORDER BY l.start_day DESC LIMIT 10", ((emp_code or "").strip(),)).fetchall()
    return [dict(r) for r in rows]


def recent_decisions(days=30):
    since = (date.today() - timedelta(days=days)).isoformat()
    with db.conn() as c:
        rows = c.execute(
            "SELECT e.name, l.start_day AS 'from', l.end_day AS 'to', l.reason, l.status FROM leave l "
            "JOIN employees e ON e.id=l.employee_id WHERE l.status IN ('approved','rejected') "
            "AND l.end_day>=? ORDER BY l.start_day DESC", (since,)).fetchall()
    return [dict(r) for r in rows]