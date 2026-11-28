from datetime import date, timedelta

from . import db


def _d(x) -> date:
    return x if isinstance(x, date) else date.fromisoformat(x)


def working_days(start, end):
    """Mon-Fri, plus any other day on which someone actually checked in."""
    s, e = _d(start), _d(end)
    with db.conn() as c:
        extra = {r["day"] for r in c.execute(
            "SELECT DISTINCT day FROM attendance WHERE day BETWEEN ? AND ?",
            (s.isoformat(), e.isoformat()))}
    days, d = [], s
    while d <= e:
        if d.weekday() < 5 or d.isoformat() in extra:
            days.append(d.isoformat())
        d += timedelta(days=1)
    return days


def _leave(c, emp_id, day):
    """Reason string if the employee has approved leave on `day`, else None."""
    r = c.execute("SELECT reason FROM leave WHERE employee_id=? AND status='approved' "
                  "AND ? BETWEEN start_day AND end_day", (emp_id, day)).fetchone()
    return (r["reason"] or "leave") if r else None


def summary(start, end):
    """Per employee: on_time / late / on_leave / absent counts (future days and days before joining are ignored)."""
    s, e = _d(start), min(_d(end), date.today())
    days = working_days(s, e) if s <= e else []
    rows = []
    with db.conn() as c:
        people = c.execute("SELECT id, emp_code, name, client_site, joined_on FROM employees "
                           "WHERE active=1 ORDER BY name").fetchall()
        for p in people:
            joined = p["joined_on"] or "0000-00-00"
            my_days = [d for d in days if d >= joined]
            att = {r["day"]: r["status"] for r in c.execute(
                "SELECT day, status FROM attendance WHERE employee_id=? AND day BETWEEN ? AND ?",
                (p["id"], s.isoformat(), e.isoformat()))}
            on_time = late = on_leave = absent = 0
            for day in my_days:
                if day in att:
                    if att[day] == "late":
                        late += 1
                    else:
                        on_time += 1
                elif _leave(c, p["id"], day):
                    on_leave += 1
                else:
                    absent += 1
            rows.append(dict(emp_code=p["emp_code"], name=p["name"], client_site=p["client_site"],
                             working_days=len(my_days), on_time=on_time, late=late,
                             on_leave=on_leave, absent=absent))
    return rows


def late_list(start, end):
    with db.conn() as c:
        rows = c.execute(
            "SELECT e.name, e.emp_code, a.day, substr(a.check_in,12,5) AS check_in_time "
            "FROM attendance a JOIN employees e ON e.id=a.employee_id "
            "WHERE a.status='late' AND a.day BETWEEN ? AND ? ORDER BY a.day, a.check_in",
            (_d(start).isoformat(), _d(end).isoformat())).fetchall()
    return [dict(r) for r in rows]


def absent_on(day):
    """Everyone with no check-in on `day`, each marked with their leave reason if they have approved leave."""
    day = _d(day).isoformat()
    with db.conn() as c:
        rows = c.execute(
            "SELECT id, emp_code, name, client_site FROM employees WHERE active=1 AND id NOT IN "
            "(SELECT employee_id FROM attendance WHERE day=?) ORDER BY name", (day,)).fetchall()
        return [dict(emp_code=r["emp_code"], name=r["name"], client_site=r["client_site"],
                     on_leave=_leave(c, r["id"], day)) for r in rows]


def employee_history(query, start, end):
    with db.conn() as c:
        # match the employee code, or a name that starts with the text, or any word in it that does
        emp = c.execute("SELECT id, emp_code, name, joined_on FROM employees "
                        "WHERE lower(emp_code)=lower(?) OR lower(name) LIKE lower(?) OR lower(name) LIKE lower(?) "
                        "LIMIT 1", (query, f"{query}%", f"% {query}%")).fetchone()
        if not emp:
            return {"error": f"No employee matching '{query}'"}
        s, e = _d(start), min(_d(end), date.today())
        days = working_days(s, e) if s <= e else []
        joined = emp["joined_on"] or "0000-00-00"
        days = [d for d in days if d >= joined]
        att = {r["day"]: (r["status"], r["check_in"][11:16]) for r in c.execute(
            "SELECT day, status, check_in FROM attendance WHERE employee_id=? AND day BETWEEN ? AND ?",
            (emp["id"], s.isoformat(), e.isoformat()))}
        out = []
        for day in days:
            if day in att:
                out.append(dict(day=day, status=att[day][0], check_in=att[day][1]))
            else:
                reason = _leave(c, emp["id"], day)
                out.append(dict(day=day, status="on_leave" if reason else "absent", note=reason or ""))
    return {"employee": emp["name"], "emp_code": emp["emp_code"], "days": out}


def spoof_list(start, end):
    with db.conn() as c:
        rows = c.execute(
            "SELECT s.ts, COALESCE(e.name,'unknown') AS claimed_identity, s.note "
            "FROM spoof_attempts s LEFT JOIN employees e ON e.id=s.employee_id "
            "WHERE substr(s.ts,1,10) BETWEEN ? AND ? ORDER BY s.ts DESC",
            (_d(start).isoformat(), _d(end).isoformat())).fetchall()
    return [dict(r) for r in rows]


# ---------- used by the agent ----------
def absentees(day):
    """Active employees with no check-in on `day` (leave is NOT considered here)."""
    day = _d(day).isoformat()
    with db.conn() as c:
        rows = c.execute(
            "SELECT id, emp_code, name, email, client_site FROM employees WHERE active=1 AND id NOT IN "
            "(SELECT employee_id FROM attendance WHERE day=?) ORDER BY name", (day,)).fetchall()
    return [dict(r) for r in rows]


def counts(day):
    """(total active staff, how many checked in) on `day`."""
    day = _d(day).isoformat()
    with db.conn() as c:
        total = c.execute("SELECT COUNT(*) n FROM employees WHERE active=1").fetchone()["n"]
        checked = c.execute("SELECT COUNT(*) n FROM attendance a JOIN employees e ON e.id=a.employee_id "
                            "WHERE a.day=? AND e.active=1", (day,)).fetchone()["n"]
    return total, checked


def has_attendance(emp_id, day):
    with db.conn() as c:
        return c.execute("SELECT 1 FROM attendance WHERE employee_id=? AND day=?",
                         (emp_id, _d(day).isoformat())).fetchone() is not None


def on_leave(emp_id, day):
    """Leave reason if the employee has approved leave on `day`, else None."""
    with db.conn() as c:
        return _leave(c, emp_id, _d(day).isoformat())


def absences_recent(emp_id, day, n=5):
    """Unexcused absences (no check-in, no approved leave) among the last n working days up to `day`.
    Days before the employee joined don't count."""
    day = _d(day)
    with db.conn() as c:
        row = c.execute("SELECT joined_on FROM employees WHERE id=?", (emp_id,)).fetchone()
        joined = (row["joined_on"] if row else None) or "0000-00-00"
        days = [d for d in working_days(day - timedelta(days=14), day) if d >= joined][-n:]
        out = []
        for dd in days:
            has = c.execute("SELECT 1 FROM attendance WHERE employee_id=? AND day=?", (emp_id, dd)).fetchone()
            if not has and not _leave(c, emp_id, dd):
                out.append(dd)
    return out


def pending_actions():
    with db.conn() as c:
        rows = c.execute(
            "SELECT a.id, a.day, a.action_type, a.subject, a.body, a.reason, e.name, e.emp_code "
            "FROM agent_actions a LEFT JOIN employees e ON e.id=a.employee_id "
            "WHERE a.status='pending' ORDER BY a.id").fetchall()
    return [dict(r) for r in rows]


# ---------- smarter follow-up ----------
def pending_leave(emp_id, day):
    """Reason if the employee has a leave request that is still waiting for approval on `day`, else None."""
    with db.conn() as c:
        r = c.execute("SELECT reason FROM leave WHERE employee_id=? AND status='pending' "
                      "AND ? BETWEEN start_day AND end_day", (emp_id, _d(day).isoformat())).fetchone()
    return (r["reason"] or "leave request") if r else None


def assess(emp_id, day, n=5):
    """Everything the agent needs to judge one absence: dates, streak, earlier contact, explanation,
    a waiting leave request, and whether this is serious (so a manager must decide)."""
    from . import notes
    from .config import SERIOUS_ABSENCES
    day_d = _d(day)
    day_iso = day_d.isoformat()
    with db.conn() as c:
        row = c.execute("SELECT joined_on FROM employees WHERE id=?", (emp_id,)).fetchone()
        joined = (row["joined_on"] if row else None) or "0000-00-00"
        since = (day_d - timedelta(days=7)).isoformat()
        contacted = c.execute(
            "SELECT 1 FROM agent_actions WHERE employee_id=? "
            "AND action_type IN ('absence_checkin','escalation_email') AND status IN ('auto_sent','approved') "
            "AND day<? AND day>=?", (emp_id, day_iso, since)).fetchone() is not None
    recent = [d for d in working_days(day_d - timedelta(days=14), day_d) if d >= joined][-n:]
    dates = absences_recent(emp_id, day_d, n)
    streak = 0
    for d in reversed(recent):
        if d in dates:
            streak += 1
        else:
            break
    note = notes.get_note(emp_id, day_iso)

    why = []
    if len(dates) >= SERIOUS_ABSENCES:
        why.append(f"{len(dates)} unexcused absences in the last {n} working days ({', '.join(dates)})")
    if streak >= 2 and contacted and not note:
        why.append(f"absent {streak} days in a row after already being contacted, with no explanation")
    return {"dates": dates, "count": len(dates), "streak": streak, "contacted_before": contacted,
            "note": note, "pending_leave": pending_leave(emp_id, day_d), "serious": bool(why),
            "why": "; ".join(why)}