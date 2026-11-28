"""One command that checks every part of SmartAttend and prints PASS / FAIL / SKIP.

It works on a COPY of your database, so your real data is never changed.
    python -m app.selftest              everything (uses your camera and the Gemini API)
    python -m app.selftest --no-camera  skip the camera checks
    python -m app.selftest --no-ai      skip the Gemini checks
"""
import shutil
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

RESULTS = []
TODAY = date.today()


def check(name, fn):
    try:
        out = fn()
        if isinstance(out, tuple) and out[0] == "SKIP":
            status, detail = "SKIP", out[1]
        else:
            status, detail = "PASS", out or ""
    except AssertionError as e:
        status, detail = "FAIL", str(e) or "a check did not hold"
    except Exception as e:                      # a missing library, a bad key, no network...
        status, detail = "FAIL", f"{type(e).__name__}: {str(e)[:160]}"
    RESULTS.append((status, name, detail))
    print(f"[{status}] {name}" + (f"  -  {detail}" if detail else ""), flush=True)


def make_emp(code, joined_days_ago=0):
    """A temporary test employee (exists only in the copy of the database)."""
    from app import db
    joined = (TODAY - timedelta(days=joined_days_ago)).isoformat()
    db.upsert_employee(code, f"Selftest {code}", f"{code.lower()}@example.com", "Selftest",
                       consent=True, joined_on=joined)
    with db.conn() as c:
        return c.execute("SELECT id FROM employees WHERE emp_code=?", (code,)).fetchone()["id"]


# ---------------------------------------------------------------- the checks
def t_tables():
    from app import db
    need = {"employees", "attendance", "leave", "spoof_attempts", "agent_actions", "emails", "audit_log"}
    with db.conn() as c:
        have = {r["name"] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not need - have, f"missing tables: {sorted(need - have)}"
    return f"{len(need)} tables present"


def t_crypto():
    from app.crypto import decrypt_vec, encrypt_vec
    vec = [0.123456 * i for i in range(128)]
    token = encrypt_vec(vec)
    assert "0.123456" not in token, "face data is NOT encrypted"
    assert max(abs(a - b) for a, b in zip(vec, decrypt_vec(token))) < 1e-9, "decryption gave different numbers"
    return "face templates are stored encrypted and decrypt correctly"


def t_enrolled():
    from app import db
    people = db.employees_with_encodings()
    if not people:
        return ("SKIP", "nobody has a face enrolled yet (run python -m app.enroll ...)")
    return "faces enrolled for: " + ", ".join(p["name"] for p in people[:6])


def t_attendance():
    from app import db
    emp = make_emp("ST01")
    status, created = db.mark_attendance(emp, 0.9)
    assert created and status in ("present", "late"), "first check-in was not recorded"
    assert db.mark_attendance(emp, 0.9)[1] is False, "a second check-in on the same day was not ignored"
    return f"check-in recorded as {status}; a second one the same day is ignored"


def t_queries():
    from app import queries
    monday = TODAY - timedelta(days=TODAY.weekday())
    total, checked = queries.counts(TODAY)
    queries.summary(monday, TODAY)
    queries.late_list(monday, TODAY)
    queries.absent_on(TODAY)
    queries.spoof_list(monday, TODAY)
    return f"{total} staff, {checked} checked in today (in the copy)"


def t_joined_rule():
    from app import queries
    make_emp("ST02")                                   # joined today
    row = [r for r in queries.summary(TODAY - timedelta(days=10), TODAY) if r["emp_code"] == "ST02"][0]
    assert row["working_days"] <= 1, f"counted {row['working_days']} days before they joined"
    return "days before someone joined are not counted as absences"


def t_leave():
    from app import leaves, mailer, queries
    emp = make_emp("ST03")
    tomorrow = TODAY + timedelta(days=1)
    ok, msg = leaves.request_leave("ST03", TODAY, TODAY, "selftest leave")
    assert ok, msg
    assert any("Leave request" in e["subject"] for e in mailer.outbox(5)), "the manager was not emailed"
    assert leaves.request_leave("ST03", TODAY, TODAY, "again")[0] is False, "an overlapping request was accepted"
    pending = [r for r in leaves.pending_requests() if r["emp_code"] == "ST03"]
    assert len(pending) == 1, "the request is not waiting for approval"
    assert queries.on_leave(emp, TODAY) is None, "pending leave was counted before approval"
    assert leaves.approve(pending[0]["id"]) and queries.on_leave(emp, TODAY), "approved leave is not counted"
    assert leaves.approve(pending[0]["id"]) is False, "a request could be approved twice"
    assert leaves.request_leave("ST03", tomorrow, tomorrow, "selftest reject")[0]
    rid = [r["id"] for r in leaves.pending_requests() if r["emp_code"] == "ST03"][0]
    assert leaves.reject(rid) and queries.on_leave(emp, tomorrow) is None, "rejected leave was counted"
    return "request, manager email, approval, rejection and the rules around them all work"


def t_enroll_requests():
    import numpy as np
    from app import db, newhire
    newhire.save_request("ST04", "Selftest New", "n@example.com", "Lab", np.zeros(128))
    codes = lambda: [p["emp_code"] for p in db.employees_with_encodings()]
    assert "ST04" not in codes(), "a new person was recognised BEFORE a manager approved"
    req = [r for r in newhire.pending_requests() if r["emp_code"] == "ST04"]
    assert req and newhire.approve(req[0]["id"]) and "ST04" in codes(), "approval did not enable recognition"
    newhire.save_request("ST05", "Selftest Reject", "r@example.com", "Lab", np.zeros(128))
    rid = [r["id"] for r in newhire.pending_requests() if r["emp_code"] == "ST05"][0]
    assert newhire.reject(rid) and not newhire.code_exists("ST05"), "rejecting did not delete the request"
    return "new people wait for approval; approve enables them; reject deletes their face data"


def t_agent_rules():
    from app import agent, mailer, queries
    serious = make_emp("ST10", joined_days_ago=10)     # absent for days, no leave
    attended = make_emp("ST11", joined_days_ago=10)
    routine = make_emp("ST12")                          # absent only today
    on_leave = make_emp("ST13", joined_days_ago=10)
    from app import db
    db.mark_attendance(attended, 0.9)
    with db.conn() as c:
        c.execute("INSERT INTO leave(employee_id,start_day,end_day,reason,status) VALUES(?,?,?,?,'approved')",
                  (on_leave, TODAY.isoformat(), TODAY.isoformat(), "selftest"))
    ctx = agent.Run(TODAY.isoformat())
    tool = {f.__name__: f for f in agent.make_tools(ctx)}

    found = {p["emp_code"] for p in tool["find_absentees"]()["no_checkin"]}
    assert "ST10" in found and "ST12" in found and "ST11" not in found, "find_absentees listed the wrong people"
    assert "BLOCKED" in tool["send_email"]("ST10", "x", "y").get("error", ""), "a SERIOUS case could be emailed directly"
    assert tool["request_approval"]("ST10", "Checking in", "Hi", "absent for days").get("ok"), "serious case not queued"
    assert "BLOCKED" in tool["send_email"]("ST11", "x", "y").get("error", ""), "someone who attended could be emailed"
    assert "BLOCKED" in tool["send_email"]("ST13", "x", "y").get("error", ""), "someone on leave could be emailed"
    assert tool["send_email"]("ST12", "We missed you", "Hi").get("ok"), "a routine case could not be emailed"
    assert "error" in tool["send_email"]("ST12", "again", "again"), "the same person could be emailed twice"
    assert "error" in tool["request_approval"]("ST12", "x", "y", "z"), "a routine case was sent for approval"
    assert tool["send_manager_summary"]("Summary", "...").get("ok"), "the manager summary was not sent"
    assert "error" in tool["send_manager_summary"]("Summary", "again"), "the summary was sent twice"
    pending = [p for p in queries.pending_actions() if p["emp_code"] == "ST10"]
    assert pending and agent.approve_action(pending[0]["id"]), "the manager could not approve the serious case"
    assert any(e["to_addr"] == "st10@example.com" for e in mailer.outbox(10)), "approval did not send the email"
    return "serious cases wait for a human; no emails to people who attended or are on leave; no duplicates"


def t_report(tmp):
    from app import reports
    reports.REPORTS_DIR = tmp / "reports"
    reports.REPORTS_DIR.mkdir(exist_ok=True)
    md, path = reports.build("this", use_ai=False)
    assert path.exists() and "Attendance rate" in md, "the report was not created"
    return "weekly report builds (tables and numbers)"


def t_liveness():
    from app import liveness as L

    def lm(ear, yaw):
        h = 5 * ear
        eye = [(0, 0), (3, h), (7, h), (10, 0), (7, -h), (3, -h)]
        return {"left_eye": eye, "right_eye": eye, "chin": [(i * 100 / 16, 80) for i in range(17)],
                "nose_tip": [(100 * yaw + d, 50) for d in (-2, -1, 0, 1, 2)]}

    def run(frames):
        ch, t = L.LivenessChallenge(), 0.0
        ch.step_started = 0.0                             # the test uses its own clock, starting at 0
        for ear, yaw in frames:
            t += 0.1
            if ch.update(lm(ear, yaw), t) != "running":
                break
        while ch.state == "running" and t < 100:          # let the clock run out
            t += 0.1
            ch.update(None, t)
        return ch.state

    person = ([(0.28, 0.5)] * 12 + [(0.12, 0.5)] + [(0.28, 0.5)] * 6
              + [(0.28, 0.66)] * 6 + [(0.28, 0.5)] * 4 + [(0.28, 0.34)] * 6 + [(0.28, 0.5)] * 4)
    photo = [(0.28, 0.5)] * int((L.STEP_SECONDS + 3) * 10)
    assert run(person) == "passed", "a real person (blink, left, right) did not pass"
    assert run(photo) == "failed", "a still photo did not fail"
    return "a person who blinks and turns left and right passes; a still photo fails"


def t_camera():
    import cv2
    from app.config import CAMERA_INDEX
    cap = cv2.VideoCapture(CAMERA_INDEX)
    try:
        assert cap.isOpened(), "the camera could not be opened (close other apps that use it)"
        ok, frame = cap.read()
        assert ok and frame is not None, "the camera opened but gave no picture"
    finally:
        cap.release()
    return f"camera {CAMERA_INDEX} works ({frame.shape[1]}x{frame.shape[0]})"


def t_face():
    import cv2
    import face_recognition
    from app import db
    from app.config import CAMERA_INDEX, MATCH_TOLERANCE
    from app.recognizer import Recognizer
    rec = Recognizer()
    if rec.empty:
        return ("SKIP", "nobody is enrolled yet")
    cap = cv2.VideoCapture(CAMERA_INDEX)
    best = None
    try:
        for _ in range(40):                              # about 2 seconds: give the camera time to settle
            ok, frame = cap.read()
            if not ok:
                continue
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            locs = face_recognition.face_locations(rgb)
            if locs:
                enc = face_recognition.face_encodings(rgb, locs[:1])[0]
                dist = float(face_recognition.face_distance(rec.vecs, enc).min())
                if best is None or dist < best[0]:
                    best = (dist, int(face_recognition.face_distance(rec.vecs, enc).argmin()))
    finally:
        cap.release()
    if best is None:
        return ("SKIP", "no face was seen: sit in front of the camera, in good light, and run it again")
    dist, idx = best
    name = rec.names[rec.ids[idx]]
    assert dist <= MATCH_TOLERANCE, (f"a face was seen but NOT recognised (closest: {name}, distance {dist:.2f}, "
                                      f"limit {MATCH_TOLERANCE}). Is this an enrolled person?")
    return f"recognised as {name} (distance {dist:.2f}, limit {MATCH_TOLERANCE})"


def t_ai():
    from app import llm
    reply = llm.complete("Reply with exactly one word.", "Say OK")
    assert reply, "Gemini returned an empty answer"
    return f"Gemini replied: {reply[:40]!r}"


def t_ai_records():
    from app import assistant
    answer = assistant.ask("Who was late today? Answer in one short sentence.")
    assert answer and "Sorry" not in answer[:12], "the assistant could not answer"
    return answer.replace("\n", " ")[:90]


# ---------------------------------------------------------------- runner
def main():
    args = set(sys.argv[1:])
    from app import config, db, mailer

    tmp = Path(tempfile.mkdtemp(prefix="smartattend_selftest_"))
    if config.DB_PATH.exists():
        shutil.copy(config.DB_PATH, tmp / "test.db")
    db.DB_PATH = tmp / "test.db"                         # everything below uses the COPY
    mailer.SEND_REAL_EMAIL = False                       # never send a real email from a test
    db.init_db()

    print("SmartAttend self-test (your real data is not touched)\n")
    check("Database tables", t_tables)
    check("Face data is encrypted", t_crypto)
    check("Enrolled people", t_enrolled)
    check("Attendance marking", t_attendance)
    check("Reports and queries", t_queries)
    check("Joined-date rule", t_joined_rule)
    check("Leave requests", t_leave)
    check("New-person enrollment needs approval", t_enroll_requests)
    check("Agent safety rules", t_agent_rules)
    check("Weekly report", lambda: t_report(tmp))
    check("Blink + head-turn challenge (simulated)", t_liveness)
    if "--no-camera" in args:
        RESULTS.append(("SKIP", "Camera", "skipped"))
        RESULTS.append(("SKIP", "Face recognition", "skipped"))
        print("[SKIP] Camera and face recognition  -  skipped (--no-camera)")
    else:
        check("Camera", t_camera)
        check("Face recognition (sit in front of the camera)", t_face)
    if "--no-ai" in args:
        print("[SKIP] Gemini checks  -  skipped (--no-ai)")
        RESULTS.append(("SKIP", "Gemini", "skipped"))
    else:
        check("Gemini connection", t_ai)
        check("Assistant answers from your records", t_ai_records)

    shutil.rmtree(tmp, ignore_errors=True)
    n = {s: sum(1 for r in RESULTS if r[0] == s) for s in ("PASS", "FAIL", "SKIP")}
    print(f"\n{n['PASS']} passed, {n['FAIL']} failed, {n['SKIP']} skipped")
    for status, name, detail in RESULTS:
        if status == "FAIL":
            print(f"  FIX: {name}: {detail}")
    sys.exit(1 if n["FAIL"] else 0)


if __name__ == "__main__":
    main()
    