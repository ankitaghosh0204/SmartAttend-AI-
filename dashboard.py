import re
import time
from datetime import date

import pandas as pd
import streamlit as st

from app import agent, assistant, auth, db, leaves, mailer, newhire, notes, queries, reports

db.init_db()
st.set_page_config(page_title="SmartAttend AI", page_icon="✅", layout="wide")

EMAIL_OK = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def show(rows, empty="Nothing to show."):
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True)
    else:
        st.info(empty)


def manager_only(page):
    """Even if someone reached a manager page by accident, it refuses to show anything."""
    def guarded():
        if st.session_state.get("role") != "manager":
            st.error("This page is for managers only.")
            st.stop()
        page()
    guarded.__name__ = page.__name__
    return guarded


# ---------- small read/write helpers used only by the dashboard ----------
def today_board(day):
    with db.conn() as c:
        rows = c.execute(
            "SELECT e.name, e.emp_code, e.client_site, substr(a.check_in,12,8) AS time, a.status, "
            "ROUND(a.confidence,2) AS match_score FROM attendance a "
            "JOIN employees e ON e.id=a.employee_id WHERE a.day=? ORDER BY a.check_in", (day,)).fetchall()
    return [dict(r) for r in rows]


def employees_overview():
    with db.conn() as c:
        rows = c.execute(
            "SELECT id, emp_code, name, email, client_site, joined_on, consent, "
            "(encoding IS NOT NULL) AS face_enrolled FROM employees WHERE active=1 ORDER BY name").fetchall()
    return [dict(r) for r in rows]


def my_checkins(emp_id, start):
    with db.conn() as c:
        rows = c.execute(
            "SELECT day, substr(check_in,12,8) AS time, status FROM attendance "
            "WHERE employee_id=? AND day>=? ORDER BY day DESC", (emp_id, start.isoformat())).fetchall()
    return [dict(r) for r in rows]


def delete_face_data(emp_id):
    """Right to erasure: remove the face template and withdraw consent."""
    with db.conn() as c:
        c.execute("UPDATE employees SET encoding=NULL, consent=0 WHERE id=?", (emp_id,))
    db.audit("hr", "face_data_deleted", f"employee id {emp_id}")


def update_email(emp_id, email):
    email = (email or "").strip()
    if not EMAIL_OK.match(email):
        return False
    with db.conn() as c:
        c.execute("UPDATE employees SET email=? WHERE id=?", (email, emp_id))
    db.audit("manager", "email_changed", f"employee id {emp_id}")
    return True


# ================= sign in =================
def login_screen():
    st.title("SmartAttend AI")
    st.caption("Sign in to continue.")
    locked_until = st.session_state.get("locked_until", 0.0)
    if time.time() < locked_until:
        st.error(f"Too many wrong attempts. Try again in {int(locked_until - time.time()) + 1} seconds.")
        return

    def failed():
        n = st.session_state.get("fails", 0) + 1
        st.session_state["fails"] = n
        if n >= 5:
            st.session_state["locked_until"] = time.time() + 60
            st.session_state["fails"] = 0
        st.error("That did not match. Please check and try again.")

    who = st.radio("I am a", ["Employee", "Manager / HR"], horizontal=True)
    if who == "Employee":
        code = st.text_input("Employee code")
        pin = st.text_input("PIN", type="password")
        st.caption("Forgot your PIN? Ask your manager for a new one.")
        if st.button("Sign in"):
            emp = auth.login_employee(code, pin)
            if emp:
                st.session_state.update(role="employee", employee=emp, fails=0)
                st.rerun()
            else:
                failed()
    else:
        if not auth.manager_login_enabled():
            st.warning("Manager sign-in is not set up yet. Add MANAGER_PASSWORD=... to the .env file and restart.")
        password = st.text_input("Manager password", type="password")
        if st.button("Sign in as manager"):
            if auth.login_manager(password):
                st.session_state.update(role="manager", fails=0)
                st.rerun()
            else:
                failed()


# ================= employee pages =================
def page_my_attendance():
    me = st.session_state["employee"]
    st.header(f"Hello, {me['name'].split()[0]}")
    st.caption(f"Emails about your attendance and leave are sent to {me['email']}.")
    today = date.today()
    start = today.replace(day=1)
    mine = [r for r in queries.summary(start, today) if r["emp_code"] == me["emp_code"]]
    if mine:
        r = mine[0]
        cols = st.columns(4)
        cols[0].metric("On time", r["on_time"])
        cols[1].metric("Late", r["late"])
        cols[2].metric("On leave", r["on_leave"])
        cols[3].metric("Absent", r["absent"])
    st.subheader("Your check-ins this month")
    show(my_checkins(me["id"], start), "No check-ins yet this month.")


def page_request_leave():
    me = st.session_state["employee"]
    st.header("Request leave")
    st.caption("Your manager is notified and decides. Approved leave is never counted as an absence.")
    c1, c2 = st.columns(2)
    start = c1.date_input("From", value=date.today())
    end = c2.date_input("To", value=date.today())
    reason = st.text_input("Reason (short)")
    if st.button("Submit leave request"):
        ok, message = leaves.request_leave(me["emp_code"], start, end, reason)
        if ok:
            st.success(message)
        else:
            st.error(message)
    st.subheader("Your recent requests")
    show(leaves.my_requests(me["emp_code"]), "No requests yet.")


def page_explain_absence():
    me = st.session_state["employee"]
    st.header("Explain an absence")
    st.caption("Missed a day? Tell your manager why. The follow-up agent will see it and will not email you about that day.")
    day = st.date_input("Which day?", value=date.today())
    note = st.text_area("What happened? (short)")
    if st.button("Send explanation"):
        ok, message = notes.add_note(me["emp_code"], day, note)
        if ok:
            st.success(message)
        else:
            st.error(message)
    st.subheader("Your recent explanations")
    show(notes.my_notes(me["emp_code"]), "None yet.")
    
    
# ================= manager pages =================
@manager_only
def page_today():
    st.header("Today")
    st.caption("The camera runs separately (python -m app.attendance_cam). Press Refresh to see new check-ins.")
    st.button("Refresh")
    today = date.today().isoformat()
    total, checked = queries.counts(today)
    board = today_board(today)
    late_n = sum(1 for r in board if r["status"] == "late")
    missing = queries.absent_on(today)
    leave_n = sum(1 for p in missing if p["on_leave"])
    spoofs = queries.spoof_list(today, today)

    cols = st.columns(5)
    cols[0].metric("Staff", total)
    cols[1].metric("Checked in", checked)
    cols[2].metric("Late", late_n)
    cols[3].metric("Not in (no leave)", len(missing) - leave_n)
    cols[4].metric("Fake faces rejected", len(spoofs))

    st.subheader("Checked in")
    show(board, "Nobody has checked in yet today.")
    st.subheader("Not checked in")
    show([{"name": p["name"], "employee": p["emp_code"], "site": p["client_site"],
           "status": f"On leave: {p['on_leave']}" if p["on_leave"] else "No check-in"} for p in missing],
         "Everyone has checked in.")
    st.subheader("Rejected spoof attempts today")
    show(spoofs, "None today.")


@manager_only
def page_ask():
    st.header("Ask SmartAttend")
    st.caption("Try: Who was late this week? | Who is absent today? | How many days has Neha missed this week?")
    chat = st.session_state.setdefault("chat", [])
    for m in chat:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
    q = st.chat_input("Ask about attendance...")
    if q:
        with st.chat_message("user"):
            st.markdown(q)
        with st.chat_message("assistant"):
            with st.spinner("Checking the records..."):
                try:
                    answer = assistant.ask(q, chat)
                except Exception as e:
                    answer = f"Sorry, something went wrong: {e}"
            st.markdown(answer)
        chat.append({"role": "user", "content": q})
        chat.append({"role": "assistant", "content": answer})


@manager_only
def page_agent():
    st.header("Absence follow-up agent")
    st.caption("Finds today's absentees, checks leave, emails routine cases, and holds serious cases "
               "for your approval. Nothing serious is ever sent without you.")
    c1, c2 = st.columns(2)
    if c1.button("Run agent now"):
        with st.spinner("The agent is working (this can take a minute)..."):
            try:
                st.session_state["agent_result"] = agent.run()
            except Exception as e:
                st.session_state["agent_result"] = {"error": str(e)}
        st.rerun()
    if c2.button("Reset today's agent actions (for re-running the demo)"):
        agent.reset_day()
        st.session_state.pop("agent_result", None)
        st.rerun()

    res = st.session_state.get("agent_result")
    if res:
        if "error" in res:
            st.error(res["error"])
        else:
            st.subheader("What the agent did")
            show([{"step": i + 1, "tool": ev["tool"], "employee": ev["args"].get("emp_code", ""),
                   "result": ("BLOCKED: " + ev["result"]["error"]) if "error" in ev["result"] else "ok"}
                  for i, ev in enumerate(res["events"])])
            if res["recap"]:
                st.write(res["recap"])
            if res["unhandled"]:
                st.warning("Not handled, run the agent again: " + ", ".join(res["unhandled"]))

    st.subheader("Waiting for your approval")
    pending = queries.pending_actions()
    if not pending:
        st.info("Nothing waiting.")
    for a in pending:
        with st.container(border=True):
            st.markdown(f"**{a['name']}** ({a['emp_code']})")
            st.caption(a["reason"])
            subject = st.text_input("Subject", a["subject"], key=f"subject{a['id']}")
            body = st.text_area("Message (you can edit it)", a["body"], height=170, key=f"body{a['id']}")
            b1, b2 = st.columns(2)
            if b1.button("Approve and send", key=f"approve{a['id']}"):
                agent.approve_action(a["id"], subject, body)
                st.rerun()
            if b2.button("Reject", key=f"reject{a['id']}"):
                agent.reject_action(a["id"])
                st.rerun()

    st.subheader("Outbox (latest emails)")
    sent = mailer.outbox(10)
    if not sent:
        st.info("No emails yet.")
    for e in sent:
        with st.expander(f"{e['to_addr']}: {e['subject']}"):
            st.text(e["body"])
            st.caption(f"{e['ts']} | " + ("delivered" if e["delivered"] else "saved only (test mode)"))


@manager_only
def page_report():
    st.header("Weekly report")
    which = st.radio("Week", ["this", "last"], horizontal=True)
    if st.button("Generate report"):
        with st.spinner("Writing the report..."):
            md, _ = reports.build(which)
        st.session_state["report_md"] = md
    md = st.session_state.get("report_md")
    if md:
        st.markdown(md)
        st.download_button("Download report", md, file_name=f"attendance_report_{which}.md")


@manager_only
def page_leave_requests():
    st.header("Leave requests")
    st.caption("Approve or reject. The employee is emailed, and approved leave is not counted as absence.")
    pending = leaves.pending_requests()
    if not pending:
        st.info("No leave requests waiting.")
    for r in pending:
        with st.container(border=True):
            st.markdown(f"**{r['name']}** ({r['emp_code']}): {r['start_day']} to {r['end_day']} "
                        f"({r['days']} day(s))")
            st.caption(f"Reason: {r['reason']}")
            b1, b2 = st.columns(2)
            if b1.button("Approve", key=f"leave_ok{r['id']}"):
                leaves.approve(r["id"])
                st.rerun()
            if b2.button("Reject", key=f"leave_no{r['id']}"):
                leaves.reject(r["id"])
                st.rerun()
    st.subheader("Recent decisions")
    show(leaves.recent_decisions(), "No decisions yet.")


@manager_only
def page_requests():
    st.header("New enrollment requests")
    st.caption("People who asked to be enrolled at the camera. They are not recognised until you approve. "
               "Check that the email address is really theirs.")
    requests = newhire.pending_requests()
    if not requests:
        st.info("No requests waiting.")
    for r in requests:
        with st.container(border=True):
            st.markdown(f"**{r['name']}** ({r['emp_code']}) | {r['email']} | {r['client_site']}")
            st.caption(f"Requested {r['consent_at']}. They agreed to the consent notice at the camera.")
            b1, b2 = st.columns(2)
            if b1.button("Approve (real employee)", key=f"req_ok{r['id']}"):
                newhire.approve(r["id"])
                st.rerun()
            if b2.button("Reject and delete face data", key=f"req_no{r['id']}"):
                newhire.reject(r["id"])
                st.rerun()


@manager_only
def page_people():
    st.header("Employees and privacy")
    st.caption("Faces are stored only as encrypted numeric templates, never as photos, and only with consent.")
    people = employees_overview()
    show([{"name": p["name"], "code": p["emp_code"], "email": p["email"], "site": p["client_site"],
           "joined": p["joined_on"], "consent": "yes" if p["consent"] else "no",
           "face enrolled": "yes" if p["face_enrolled"] else "no"} for p in people])
    if not people:
        return
    labels = [f"{p['name']} ({p['emp_code']})" for p in people]

    st.subheader("Sign-in PIN")
    st.caption("Creates a new PIN for an employee. It is shown once, so tell it to them privately.")
    pin_for = st.selectbox("Employee", labels, key="pin_for")
    if st.button("Create a new PIN"):
        pin = auth.set_pin(people[labels.index(pin_for)]["emp_code"])
        if pin:
            st.success(f"New PIN for {pin_for}: {pin}   (shown only once)")
        else:
            st.error("Could not create a PIN for that employee.")

    st.subheader("Change an employee's email")
    st.caption("Every employee has their own address; emails about them are sent only there.")
    email_for = st.selectbox("Employee", labels, key="email_for")
    new_email = st.text_input("New email address")
    if st.button("Save email"):
        if update_email(people[labels.index(email_for)]["id"], new_email):
            st.success("Email updated.")
        else:
            st.error("That does not look like an email address.")

    st.subheader("Delete someone's face data")
    enrolled = [p for p in people if p["face_enrolled"]]
    if not enrolled:
        st.info("No face data is stored.")
        return
    enrolled_labels = [f"{p['name']} ({p['emp_code']})" for p in enrolled]
    label = st.selectbox("Employee", enrolled_labels, key="erase_for")
    if st.button("Delete face data and withdraw consent"):
        delete_face_data(enrolled[enrolled_labels.index(label)]["id"])
        st.success("Deleted. This person will no longer be recognised by the camera.")
        st.rerun()


MANAGER_PAGES = {
    "Today": page_today,
    "Ask SmartAttend": page_ask,
    "Follow-up agent": page_agent,
    "Weekly report": page_report,
    "Leave requests": page_leave_requests,
    "Enrollment requests": page_requests,
    "Employees and privacy": page_people,
}
EMPLOYEE_PAGES = {
    "My attendance": page_my_attendance,
    "Request leave": page_request_leave,
    "Explain an absence": page_explain_absence,
}

# ================= start =================
role = st.session_state.get("role")
if role not in ("manager", "employee"):
    login_screen()
    st.stop()

pages = MANAGER_PAGES if role == "manager" else EMPLOYEE_PAGES
st.sidebar.title("SmartAttend AI")
if role == "manager":
    st.sidebar.caption("Signed in as manager")
    n_enroll, n_leave = len(newhire.pending_requests()), len(leaves.pending_requests())
    if n_enroll or n_leave:
        st.sidebar.warning(f"Waiting for you: {n_enroll} enrollment request(s), {n_leave} leave request(s)")
else:
    st.sidebar.caption(f"Signed in as {st.session_state['employee']['name']}")
if st.sidebar.button("Sign out"):
    for key in ("role", "employee", "chat", "agent_result", "report_md"):
        st.session_state.pop(key, None)
    st.rerun()
choice = st.sidebar.radio("Menu", list(pages))
st.sidebar.caption("Consent-based. Face data is encrypted. A human approves every serious action.")
pages[choice]()