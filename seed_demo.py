"""Creates 8 fake colleagues with two weeks of attendance, so the assistant and agent have data to work with."""
import os
import random
from datetime import date, datetime, timedelta

from app import config, db

random.seed(7)

DEMO = [
    ("E101", "Aarav Sharma", "Client A - Salt Lake"),
    ("E102", "Priya Das", "Client A - Salt Lake"),
    ("E103", "Rahul Mehta", "Client B - Sector V"),
    ("E104", "Sneha Roy", "Client B - Sector V"),
    ("E105", "Vikram Singh", "Client C - New Town"),
    ("E106", "Ananya Bose", "Client C - New Town"),
    ("E107", "Imran Khan", "Client A - Salt Lake"),
    ("E108", "Neha Gupta", "Client B - Sector V"),
]
TODAY_ON_TIME = {"E101", "E102", "E104"}      # checked in on time today
TODAY_LATE = {"E103"}                         # checked in late today
# E105 = on approved leave, E106 / E107 = absent today (first time), E108 = absent 3 days running


def checkin(day, late):
    h, m = map(int, config.OFFICE_START.split(":"))
    base = datetime.combine(day, datetime.min.time()).replace(hour=h, minute=m)
    if late:
        t = base + timedelta(minutes=random.randint(15, 60))
    else:
        t = base - timedelta(minutes=random.randint(0, 25))
    return t.isoformat(timespec="seconds"), ("late" if late else "present")


def main():
    db.init_db()
    today = date.today()
    codes = [d[0] for d in DEMO]
    marks = ",".join("?" * len(codes))

    # wipe any earlier demo data (your own enrolled face is never touched)
    with db.conn() as c:
        ids = [r["id"] for r in c.execute(f"SELECT id FROM employees WHERE emp_code IN ({marks})", codes)]
        for table in ("attendance", "leave", "agent_actions"):
            for i in ids:
                try:
                    c.execute(f"DELETE FROM {table} WHERE employee_id=?", (i,))
                except Exception:
                    pass
        c.execute(f"DELETE FROM employees WHERE emp_code IN ({marks})", codes)

    demo_email = os.getenv("DEMO_EMAIL", "").strip()
    for code, name, site in DEMO:
        email = demo_email or f"{code.lower()}@example.com"
        db.upsert_employee(code, name, email, site, consent=True,
                           joined_on=(today - timedelta(days=21)).isoformat())   # synthetic people, no face data

    past = [today - timedelta(days=i) for i in range(1, 15)]
    past = [d for d in past if d.weekday() < 5]                     # weekdays, most recent first
    leave_days = {past[0], today}                                   # Vikram: leave yesterday + today

    with db.conn() as c:
        ids = {r["emp_code"]: r["id"] for r in c.execute("SELECT id, emp_code FROM employees")}

        def add(code, day, late):
            ts, status = checkin(day, late)
            c.execute("INSERT OR IGNORE INTO attendance(employee_id,day,check_in,status,confidence) "
                      "VALUES(?,?,?,?,0.9)", (ids[code], day.isoformat(), ts, status))

        for code, _, _ in DEMO:
            for day in past:
                if code == "E108" and day in (past[0], past[1]):
                    continue                                        # absent two days in a row
                if code == "E105" and day in leave_days:
                    continue                                        # on leave
                p_absent = 0.0 if code in ("E106", "E107") else 0.05
                if random.random() < p_absent:
                    continue
                add(code, day, late=random.random() < 0.2)
            if code in TODAY_ON_TIME:
                add(code, today, late=False)
            elif code in TODAY_LATE:
                add(code, today, late=True)

        c.execute("INSERT INTO leave(employee_id,start_day,end_day,reason,status) VALUES(?,?,?,?,'approved')",
                  (ids["E105"], past[0].isoformat(), today.isoformat(), "Medical leave"))

    print(f"Seeded {len(DEMO)} demo employees with history up to {today}.")


if __name__ == "__main__":
    main()