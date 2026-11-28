import smtplib
from email.message import EmailMessage

from . import db
from .config import FROM_EMAIL, SEND_REAL_EMAIL, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_USER


def send(to_addr: str, subject: str, body: str) -> bool:
    """Always saves the email in the outbox table. Really sends it only if SEND_REAL_EMAIL=true in .env."""
    delivered = 0
    if SEND_REAL_EMAIL and SMTP_HOST:
        try:
            msg = EmailMessage()
            msg["From"] = FROM_EMAIL or SMTP_USER
            msg["To"] = to_addr
            msg["Subject"] = subject
            msg.set_content(body)
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as server:
                server.starttls()
                if SMTP_USER:
                    server.login(SMTP_USER, SMTP_PASSWORD)
                server.send_message(msg)
            delivered = 1
        except Exception as e:
            print(f"(email to {to_addr} could not be sent: {e})")
    with db.conn() as c:
        c.execute("INSERT INTO emails(ts,to_addr,subject,body,delivered) VALUES(?,?,?,?,?)",
                  (db.now_iso(), to_addr, subject, body, delivered))
    return bool(delivered)


def outbox(limit=30):
    with db.conn() as c:
        rows = c.execute("SELECT ts, to_addr, subject, body, delivered FROM emails "
                         "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]