# SmartAttend AI

An attendance system for staffing and consulting firms that place contract staff at client sites.
People check in with their face, fake photos are rejected, managers ask questions in plain English,
and an AI agent follows up on absences. A human approves every serious action.

## What it does

**At the camera**
- Real-time face recognition marks attendance as present or late, with a timestamp.
- Everyone who steps up must pass a **liveness challenge: blink, turn head left, turn head right**.
  A photo or screen cannot do it and is marked red as `SPOOFED`.
- An unknown (but live) person can request enrollment by pressing N. They are not recognized
  until a manager approves.

**For employees** (sign in with employee code + PIN)
- See their own attendance for the month.
- Request leave, and explain an absence.

**For managers** (sign in with a password)
- Today board: who is in, late, absent, on leave, and how many fake faces were rejected.
- **Ask SmartAttend** in plain English ("Who was late this week?"). The AI can only read records
  through fixed, read-only tools, so it cannot invent data.
- **Follow-up agent** (see below), weekly report, leave approvals, enrollment approvals.
- Employees page: create PINs, fix email addresses, delete anyone's face data.

## The follow-up agent

For today's absentees it works with six tools: find absentees, check leave, assess history, send
email, request approval, send manager summary. It
- skips people on approved leave, and never contacts people whose leave request is still pending;
- does not email anyone who has already explained their absence;
- sends a short, friendly email to routine cases, to that employee's own address;
- sends **serious cases to the manager for approval instead**: 3 or more unexcused absences in 5
  working days, or absent again on consecutive days after already being contacted with no explanation;
- emails the manager a summary (checked in, on leave, explained, emailed, waiting for approval).

The safety rules are enforced in code, not only in the AI's instructions: it cannot email a serious
case directly, email someone who attended or is on leave, or email anyone twice in a day. The facts
shown on an approval card are computed by the system, not written by the AI.
`python -m app.agent preview` shows what it would do and sends nothing.

## Responsible use

- Faces are enrolled only with consent, shown and confirmed at enrollment.
- Only an encrypted numeric template is stored, never a photo.
- Anyone's face data can be deleted from the dashboard.
- PINs are stored only as salted hashes; five wrong sign-in attempts lock sign-in for 60 seconds.
- New enrollments and serious actions need a human decision. Manager pages refuse non-managers.
- Every important action is written to an audit log.

## Tech stack

Python, OpenCV, face_recognition (dlib), SQLite, Google Gemini API (free tier), Streamlit.

## Setup (Windows, Python 3.11)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install dlib-bin
pip install face-recognition --no-deps
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and fill it in (never commit `.env`). Get a free Gemini key at
aistudio.google.com. With `SEND_REAL_EMAIL=false`, emails are saved in the dashboard Outbox
instead of being sent.

## Run

1. Enroll the first person (consent required):
   `python -m app.enroll --code E001 --name "Your Name" --email you@example.com --site "Kolkata"`
2. Give them a sign-in PIN: `python -c "from app import auth; print(auth.set_pin('E001'))"`
3. Optional demo data (8 fake colleagues, leave, absences): `python seed_demo.py`
4. Dashboard: `streamlit run dashboard.py`
5. Camera (second terminal): `python -m app.attendance_cam`   (Q quits, N requests enrollment)
6. Agent from the terminal: `python -m app.agent`   (also: `preview`, `pending`, `approve ID`, `reset`)

Check everything at once: `python -m app.selftest` (uses a copy of your data; `--no-camera`, `--no-ai`).

## Project structure

```
app/            recognition, liveness, database, assistant, agent, reports, leave, sign-in, self-test
dashboard.py    Streamlit dashboard (employee and manager views)
seed_demo.py    fake colleagues for demos
data/           database and encryption key (created at runtime, never committed)
```

## Known limits

- The challenge stops photos and screens, but a **video** of someone blinking and turning, or a 3D
  mask, could still fool it. Next step: a deep-learning anti-spoof model or a random challenge order.
- One shared manager password and no HTTPS or session timeout. Production needs single sign-on and
  separate manager accounts.
- Email addresses typed at enrollment are not verified; managers check them when approving.
- Free-tier AI keys may use prompts to improve the provider's products, so use fake data with them.
  For real employees use a paid tier or a local model.
- Face matching is not perfect; thresholds need tuning for each camera and lighting setup.
- One camera kiosk; no multi-site sync yet.

## Roadmap

Daily scheduled agent run, repeated-lateness follow-up, per-client-site summaries, email verification.