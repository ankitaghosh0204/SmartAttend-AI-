import sys
from datetime import date

from . import db, llm, mailer, queries
from .config import MANAGER_EMAIL, SERIOUS_ABSENCES

SYSTEM = f"""You are SmartAttend's absence follow-up agent for HR. For the day you are given:
1. Call find_absentees. It returns no_checkin (the people to handle) and awaiting_leave_approval (people who asked for leave that is not approved yet: never contact them).
2. For every person in no_checkin call check_leave and get_absence_history. Ask for all of them in the same step instead of one at a time.
3. Anyone on approved leave: do nothing for them.
4. If get_absence_history shows an explanation, do not email them: they have already told us why. Mention their reason in the summary.
5. Otherwise, if serious is false: call send_email with a short, warm check-in (under 90 words). Say we noticed no check-in today and ask them to explain in SmartAttend under 'Explain an absence', or to tell their manager. Use their first name. Never mention discipline, pay or consequences.
6. If serious is true: NEVER email them directly. Call request_approval with a caring but clear draft asking them to get in touch, and a one-line reason for the manager based on 'why' (include the dates and any explanation).
7. Finally call send_manager_summary exactly once: how many checked in out of the total; who is on leave; who has a leave request waiting; who explained their absence (with the reason); who was emailed; who is waiting for the manager's approval and why. Plain text, under 170 words.
Use only facts returned by the tools. Sign every email 'SmartAttend (on behalf of HR)'. When you are done, reply with a two-sentence recap."""


class Run:
    def __init__(self, day, dry=False):
        self.day = day
        self.dry = dry          # a preview: decide everything, but send and save nothing
        self.events = []

    def log(self, tool, args, result):
        self.events.append({"tool": tool, "args": args, "result": result})
        return result


def make_tools(run):
    """The actions the agent may take. Every safety rule is enforced HERE, in code,
    so even a confused model cannot email a serious case or the wrong person."""
    day = run.day

    def _emp(code):
        with db.conn() as c:
            return c.execute("SELECT * FROM employees WHERE emp_code=? AND active=1", (code,)).fetchone()

    def _handled(emp_id):
        with db.conn() as c:
            return c.execute(
                "SELECT 1 FROM agent_actions WHERE day=? AND employee_id=? "
                "AND status IN ('pending','auto_sent','approved')", (day, emp_id)).fetchone() is not None

    def _record(emp_id, action_type, severity, subject, body, reason, status):
        with db.conn() as c:
            c.execute("INSERT INTO agent_actions(created_at,day,employee_id,action_type,severity,"
                      "subject,body,reason,status) VALUES(?,?,?,?,?,?,?,?,?)",
                      (db.now_iso(), day, emp_id, action_type, severity, subject, body, reason, status))

    def find_absentees() -> dict:
        """List everyone with no check-in today. no_checkin are the people to handle (this does not yet account for approved leave). awaiting_leave_approval asked for leave that is not approved yet: never contact them."""
        total, checked = queries.counts(day)
        people, awaiting = [], []
        for p in queries.absentees(day):
            item = dict(emp_code=p["emp_code"], name=p["name"], client_site=p["client_site"])
            (awaiting if queries.pending_leave(p["id"], day) else people).append(item)
        return run.log("find_absentees", {}, {"day": day, "total_staff": total, "checked_in": checked,
                                              "no_checkin": people, "awaiting_leave_approval": awaiting})

    def check_leave(emp_code: str) -> dict:
        """Check whether an employee has approved leave today.

        Args:
            emp_code: Employee code, for example E106.
        """
        emp = _emp(emp_code)
        if not emp:
            return run.log("check_leave", {"emp_code": emp_code}, {"error": "unknown employee code"})
        reason = queries.on_leave(emp["id"], day)
        return run.log("check_leave", {"emp_code": emp_code},
                       {"emp_code": emp_code, "name": emp["name"], "on_leave": bool(reason), "reason": reason})

    def get_absence_history(emp_code: str) -> dict:
        """Assess one employee's absence: unexcused absences in the last 5 working days (including today), days in a row, whether they were already emailed earlier, any explanation they gave, and whether the case is serious (a manager must decide).

        Args:
            emp_code: Employee code, for example E106.
        """
        emp = _emp(emp_code)
        if not emp:
            return run.log("get_absence_history", {"emp_code": emp_code}, {"error": "unknown employee code"})
        a = queries.assess(emp["id"], day)
        return run.log("get_absence_history", {"emp_code": emp_code},
                       {"emp_code": emp_code, "name": emp["name"], "unexcused_absences": a["count"],
                        "dates": a["dates"], "days_in_a_row": a["streak"], "emailed_before": a["contacted_before"],
                        "explanation": a["note"] or "", "serious": a["serious"], "why": a["why"]})

    def send_email(emp_code: str, subject: str, body: str) -> dict:
        """Send a routine, friendly check-in email to an employee who was absent today without approved leave. Only allowed when the case is not serious and they have not explained yet; the system blocks anything else.

        Args:
            emp_code: Employee code, for example E106.
            subject: Email subject line.
            body: Plain-text email body, under 90 words.
        """
        args = {"emp_code": emp_code, "subject": subject}
        emp = _emp(emp_code)
        if not emp:
            return run.log("send_email", args, {"error": "unknown employee code"})
        if queries.has_attendance(emp["id"], day) or queries.on_leave(emp["id"], day):
            return run.log("send_email", args, {"error": "BLOCKED: this employee is not an unexcused absentee today."})
        a = queries.assess(emp["id"], day)
        if a["pending_leave"]:
            return run.log("send_email", args, {"error": "BLOCKED: they have a leave request waiting for approval."})
        if a["serious"]:
            return run.log("send_email", args, {
                "error": f"BLOCKED: this is a serious case ({a['why']}). A human manager must approve it. "
                         "Use request_approval instead."})
        if a["note"]:
            return run.log("send_email", args, {"error": "BLOCKED: they have already explained this absence."})
        if _handled(emp["id"]):
            return run.log("send_email", args, {"error": "Already handled for today."})
        if run.dry:
            return run.log("send_email", args, {"ok": True, "dry_run": True, "would_send_to": emp["name"]})
        mailer.send(emp["email"], subject, body)
        _record(emp["id"], "absence_checkin", "routine", subject, body, f"{a['count']} unexcused absence(s)", "auto_sent")
        db.audit("agent", "email_sent", f"{emp_code}: {subject}")
        return run.log("send_email", args, {"ok": True, "sent_to": emp["name"]})

    def request_approval(emp_code: str, subject: str, body: str, reason: str) -> dict:
        """Queue a draft email about a SERIOUS case for a human manager to approve. Nothing is sent to the employee until the manager approves.

        Args:
            emp_code: Employee code, for example E108.
            subject: Draft email subject line.
            body: Draft plain-text email body for the employee.
            reason: One line for the manager explaining why, including the absence dates.
        """
        args = {"emp_code": emp_code, "subject": subject}
        emp = _emp(emp_code)
        if not emp:
            return run.log("request_approval", args, {"error": "unknown employee code"})
        if queries.has_attendance(emp["id"], day) or queries.on_leave(emp["id"], day):
            return run.log("request_approval", args, {"error": "BLOCKED: not an unexcused absentee today."})
        a = queries.assess(emp["id"], day)
        if a["pending_leave"]:
            return run.log("request_approval", args, {"error": "BLOCKED: they have a leave request waiting for approval."})
        if not a["serious"]:
            return run.log("request_approval", args, {"error": "This case is routine: use send_email instead."})
        if _handled(emp["id"]):
            return run.log("request_approval", args, {"error": "Already handled for today."})
        if run.dry:
            return run.log("request_approval", args, {"ok": True, "dry_run": True, "would_queue_for": emp["name"]})
        # the facts shown to the manager are computed by the system, not written by the AI
        facts = a["why"] + (f". Their explanation: {a['note']}" if a["note"] else "")
        _record(emp["id"], "escalation_email", "serious", subject, body, f"{facts}. Agent note: {reason}", "pending")
        db.audit("agent", "approval_requested", f"{emp_code}: {a['why']}")
        return run.log("request_approval", args, {"ok": True, "status": "waiting for manager approval"})

    def send_manager_summary(subject: str, body: str) -> dict:
        """Send the final summary email to the manager. Call this exactly once, as the last step.

        Args:
            subject: Email subject line.
            body: Plain-text summary, under 170 words.
        """
        args = {"subject": subject}
        with db.conn() as c:
            done = c.execute("SELECT 1 FROM agent_actions WHERE day=? AND action_type='manager_summary'",
                             (day,)).fetchone()
        if done:
            return run.log("send_manager_summary", args, {"error": "The summary was already sent today."})
        if run.dry:
            return run.log("send_manager_summary", args, {"ok": True, "dry_run": True})
        mailer.send(MANAGER_EMAIL, subject, body)
        _record(None, "manager_summary", "info", subject, body, "", "auto_sent")
        db.audit("agent", "manager_summary_sent", subject)
        return run.log("send_manager_summary", args, {"ok": True})

    return [find_absentees, check_leave, get_absence_history, send_email, request_approval,
            send_manager_summary]


def _unhandled(day):
    """Absentees that still need action and got none. Computed in code, not by the AI."""
    out = []
    with db.conn() as c:
        for p in queries.absentees(day):
            if queries.on_leave(p["id"], day) or queries.pending_leave(p["id"], day):
                continue
            a = queries.assess(p["id"], day)
            if a["note"] and not a["serious"]:
                continue                                  # they explained, and it is not serious
            done = c.execute("SELECT 1 FROM agent_actions WHERE day=? AND employee_id=? "
                             "AND status IN ('pending','auto_sent','approved')", (day, p["id"])).fetchone()
            if not done:
                out.append(p["name"])
    return out


def run(day=None, dry=False):
    db.init_db()
    day = day or date.today().isoformat()
    ctx = Run(day, dry)
    recap = llm.run_with_tools(SYSTEM, [], f"Run the absence follow-up for {day}.",
                               make_tools(ctx), max_calls=30)
    return {"day": day, "dry": dry, "events": ctx.events, "recap": recap,
            "unhandled": [] if dry else _unhandled(day)}


# ---------- the human side: manager decisions ----------
def approve_action(action_id, subject=None, body=None):
    with db.conn() as c:
        a = c.execute("SELECT a.*, e.email, e.name FROM agent_actions a "
                      "JOIN employees e ON e.id=a.employee_id "
                      "WHERE a.id=? AND a.status='pending'", (action_id,)).fetchone()
        if not a:
            return False
        c.execute("UPDATE agent_actions SET status='approved', decided_at=?, subject=?, body=? WHERE id=?",
                  (db.now_iso(), subject or a["subject"], body or a["body"], action_id))
    mailer.send(a["email"], subject or a["subject"], body or a["body"])
    db.audit("manager", "approved", f"action {action_id} for {a['name']}")
    return True


def reject_action(action_id):
    with db.conn() as c:
        cur = c.execute("UPDATE agent_actions SET status='rejected', decided_at=? "
                        "WHERE id=? AND status='pending'", (db.now_iso(), action_id))
        ok = cur.rowcount == 1
    if ok:
        db.audit("manager", "rejected", f"action {action_id}")
    return ok


def reset_day(day=None):
    """Demo helper: forget today's agent actions so the agent can run again."""
    day = day or date.today().isoformat()
    with db.conn() as c:
        c.execute("DELETE FROM agent_actions WHERE day=?", (day,))


def _show(result):
    print(f"\n=== Agent run for {result['day']}" + ("  (PREVIEW: nothing is sent or saved)" if result["dry"] else "") + " ===")
    for ev in result["events"]:
        r = ev["result"]
        who = ev["args"].get("emp_code", "")
        if "error" in r:
            status = "BLOCKED: " + r["error"]
        elif r.get("dry_run"):
            status = "would do it"
        else:
            status = "ok"
        print(f"  - {ev['tool']} {who} -> {status}")
    print("\nRecap:", result["recap"] or "(no recap)")
    if result["unhandled"]:
        print("\nNOT handled (run again): " + ", ".join(result["unhandled"]))
    pend = queries.pending_actions()
    if pend and not result["dry"]:
        print("\nWaiting for your approval:")
        for p in pend:
            print(f"  [{p['id']}] {p['name']}: {p['reason']}")
        print("Approve with:  python -m app.agent approve <id>   |   Reject with:  python -m app.agent reject <id>")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["approve"] and len(args) > 1:
        print("Approved and sent." if approve_action(int(args[1])) else "Nothing pending with that id.")
    elif args[:1] == ["reject"] and len(args) > 1:
        print("Rejected." if reject_action(int(args[1])) else "Nothing pending with that id.")
    elif args[:1] == ["pending"]:
        for p in queries.pending_actions():
            print(f"[{p['id']}] {p['name']} ({p['emp_code']}): {p['reason']}\n    Subject: {p['subject']}\n{p['body']}\n")
    elif args[:1] == ["reset"]:
        reset_day()
        print("Today's agent actions cleared.")
    elif args[:1] == ["preview"]:
        _show(run(dry=True))
    else:
        _show(run())