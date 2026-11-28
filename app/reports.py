import json
import sys
from datetime import date, timedelta

from . import llm, queries
from .config import REPORTS_DIR

SYSTEM = (
    "You write short weekly attendance reports for an HR manager. "
    "Use ONLY the data provided; never invent numbers or names. "
    "Write about 100 words: one line on overall attendance, two or three notable observations "
    "(for example repeated lateness or absences), and one practical recommendation. "
    "Treat leave as excused. Plain text, no headings."
)


def week_bounds(which="this"):
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    if which == "last":
        monday -= timedelta(days=7)
    return monday, monday + timedelta(days=6)


def _table(rows, columns):
    if not rows:
        return "_None._"
    head = "| " + " | ".join(columns) + " |"
    sep = "|" + "|".join(["---"] * len(columns)) + "|"
    body = ["| " + " | ".join(str(r.get(c, "")) for c in columns) + " |" for r in rows]
    return "\n".join([head, sep] + body)


def build(which="this", use_ai=True):
    """Returns (markdown_text, saved_path)."""
    start, end = week_bounds(which)
    summary = queries.summary(start, end)
    late = queries.late_list(start, end)
    spoof = queries.spoof_list(start, end)

    attended = sum(r["on_time"] + r["late"] for r in summary)
    absent = sum(r["absent"] for r in summary)
    # leave days are excused, so they are left out of the rate
    rate = round(100 * attended / (attended + absent), 1) if attended + absent else 0.0

    narrative = ""
    if use_ai:
        facts = {"week": f"{start} to {end}", "attendance_rate_percent": rate,
                 "per_employee": summary, "late_checkins": late, "spoof_attempts_rejected": len(spoof)}
        try:
            narrative = llm.complete(SYSTEM, "Week data:\n" + json.dumps(facts, default=str))
        except Exception as e:
            narrative = f"_AI summary unavailable: {e}_"

    parts = [
        f"# Weekly attendance report\n**Week:** {start} to {end}",
        f"**Attendance rate:** {rate}% (leave days excluded)  \n"
        f"**Late check-ins:** {len(late)}  \n"
        f"**Fake-face attempts rejected:** {len(spoof)}",
    ]
    if narrative:
        parts.append("## Summary\n" + narrative)
    parts.append("## Per employee\n" + _table(
        summary, ["name", "client_site", "on_time", "late", "on_leave", "absent"]))
    parts.append("## Late check-ins\n" + _table(late, ["name", "day", "check_in_time"]))
    parts.append("## Rejected spoof attempts\n" + _table(spoof, ["ts", "claimed_identity", "note"]))

    md = "\n\n".join(parts) + "\n"
    path = REPORTS_DIR / f"week_{start}.md"
    path.write_text(md, encoding="utf-8")
    return md, path


if __name__ == "__main__":
    which = "last" if len(sys.argv) > 1 and sys.argv[1] == "last" else "this"
    text, saved = build(which)
    print(text)
    print(f"Saved to {saved}")