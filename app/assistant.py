from datetime import date, timedelta

from google.genai import types

from . import llm, queries


def _safe(fn):
    try:
        return fn()
    except Exception as e:
        return {"error": str(e)}


# ---- the tools Gemini is allowed to use (read-only) ----
# Gemini reads each function's name, type hints and docstring to understand it.

def attendance_summary(start_date: str, end_date: str) -> dict:
    """Per-employee counts of on_time, late, on_leave and absent days between two dates.

    Args:
        start_date: First day, as YYYY-MM-DD.
        end_date: Last day, as YYYY-MM-DD.
    """
    return _safe(lambda: {"employees": queries.summary(start_date, end_date)})


def late_arrivals(start_date: str, end_date: str) -> dict:
    """Every late check-in (name, date, time) between two dates.

    Args:
        start_date: First day, as YYYY-MM-DD.
        end_date: Last day, as YYYY-MM-DD.
    """
    return _safe(lambda: {"late_checkins": queries.late_list(start_date, end_date)})


def who_is_absent(day: str) -> dict:
    """Everyone with no check-in on a given day. Entries whose on_leave is set are on approved leave.

    Args:
        day: The day, as YYYY-MM-DD.
    """
    return _safe(lambda: {"no_checkin": queries.absent_on(day)})


def employee_history(employee: str, start_date: str, end_date: str) -> dict:
    """Day-by-day attendance of one employee between two dates.

    Args:
        employee: The employee's name (or part of it) or employee code.
        start_date: First day, as YYYY-MM-DD.
        end_date: Last day, as YYYY-MM-DD.
    """
    return _safe(lambda: queries.employee_history(employee, start_date, end_date))


def spoof_attempts(start_date: str, end_date: str) -> dict:
    """Rejected fake-face attempts (photo or screen held to the camera) between two dates.

    Args:
        start_date: First day, as YYYY-MM-DD.
        end_date: Last day, as YYYY-MM-DD.
    """
    return _safe(lambda: {"attempts": queries.spoof_list(start_date, end_date)})


TOOLS = [attendance_summary, late_arrivals, who_is_absent, employee_history, spoof_attempts]


def system_prompt():
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    return (
        "You are SmartAttend, an attendance assistant for HR managers.\n"
        f"Today is {today.strftime('%A')} {today.isoformat()}. Weeks run Monday to Sunday; "
        f"this week started on {monday.isoformat()}, last week started on {(monday - timedelta(days=7)).isoformat()}.\n"
        "Always use the tools to get facts. Never guess or invent attendance data. "
        "If a tool returns nothing, say so plainly. "
        "Answer briefly. Use a small table when listing several people. "
        "Treat people on approved leave as not absent."
    )


def ask(question, history=None):
    """history = earlier turns as [{'role': 'user'|'assistant', 'content': 'text'}, ...]"""
    past = []
    for m in history or []:
        role = "model" if m["role"] == "assistant" else "user"
        past.append(types.Content(role=role, parts=[types.Part.from_text(text=m["content"])]))

    answer = llm.run_with_tools(system_prompt(), past, question, TOOLS, max_calls=8)
    return answer or "Sorry, I couldn't produce an answer. Please try rephrasing the question."


def main():
    print("SmartAttend assistant. Type a question, or 'quit'.")
    history = []
    while True:
        q = input("\nYou: ").strip()
        if q.lower() in ("quit", "exit", "q"):
            break
        if not q:
            continue
        answer = ask(q, history)
        print(f"\nSmartAttend: {answer}")
        history += [{"role": "user", "content": q}, {"role": "assistant", "content": answer}]


if __name__ == "__main__":
    main()