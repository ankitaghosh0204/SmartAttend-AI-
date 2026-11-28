import time

import cv2
import face_recognition
import numpy as np

from . import db, newhire
from .config import CAMERA_INDEX
from .liveness import LivenessChallenge, yaw_ratio
from .recognizer import Recognizer

SCALE = 0.5
ID_EVERY = 3          # identify the face on every 3rd frame
ID_EVERY_BLINK = 6    # ...but only every 6th frame during the blink step, so the camera stays fast
FRONTAL = 0.08        # only identify when the face looks straight at the camera (nose near the middle)
CONFIRM = 3           # the same answer this many times in a row before we trust a NEW face
FLIP_CONFIRM = 5      # ...and this many times before we believe a face has CHANGED to someone else
RELOAD_EVERY = 30     # seconds: pick up newly approved employees without restarting
SAMPLES = 5           # face captures for a new enrollment
LOST_GRACE = 1.5      # seconds a face may vanish (for example while turning) before we start over
KEY_SPACE, KEY_ESC = 32, 27

RED, GREEN, YELLOW, ORANGE = (0, 0, 255), (0, 255, 0), (0, 255, 255), (0, 165, 255)


class Track:
    """What we know about the face currently in front of the camera."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.state = "checking"        # checking -> known | unknown
        self.emp_id: int | None = None
        self.name = ""
        self.conf = 0.0
        self.candidate = "none"        # last matcher answer (an id, or None = nobody)
        self.votes = 0
        self.confirmed = False
        self.lost_since: float | None = None   # when the face last disappeared
        self.spoof_logged = False
        self.challenge = LivenessChallenge()

    def vote(self, emp_id, name, conf):
        """Feed one matcher answer. A single odd answer can never turn a face green."""
        if emp_id == self.candidate:
            self.votes += 1
        else:
            self.candidate, self.votes = emp_id, 1

        need = FLIP_CONFIRM if self.confirmed else CONFIRM
        if self.votes >= need:
            self.state = "known" if emp_id is not None else "unknown"
            if emp_id != self.emp_id or not self.confirmed:
                if self.confirmed:     # a different person stepped in: they must prove they are live too
                    self.challenge = LivenessChallenge()
                    self.spoof_logged = False
                self.emp_id, self.name, self.conf = emp_id, name, conf
                self.confirmed = True
        elif emp_id != self.emp_id:
            self.state = "checking"    # disagreement: stop trusting the old answer straight away


def ask_details():
    """Asks the new person for their details in the terminal. Returns a dict, or None if cancelled."""
    print("\n=== NEW PERSON: ENROLLMENT REQUEST ===")
    print("(Look at this terminal window. Leave a field empty to cancel.)")
    code = input("Employee code (for example E201): ").strip()
    if not code:
        return None
    if newhire.code_exists(code):
        print("That employee code already exists.")
        return None
    name = input("Full name: ").strip()
    if not name:
        return None
    email = input("Email: ").strip()
    if "@" not in email:
        print("That does not look like an email address.")
        return None
    site = input("Client site / location [Head Office]: ").strip() or "Head Office"
    print("\nCONSENT: your face will be converted to a numeric template and stored encrypted, only to "
          "mark your attendance. No photos are saved. HR must approve this request, and you can ask HR "
          "to delete your data at any time.")
    if input("Type YES to agree: ").strip().upper() != "YES":
        print("No consent given. Nothing was saved.")
        return None
    return dict(code=code, name=name, email=email, site=site)


def main():
    db.init_db()
    rec = Recognizer()
    if rec.empty:
        raise SystemExit("Nobody is enrolled yet. Run: python -m app.enroll ...")

    cap = cv2.VideoCapture(CAMERA_INDEX)
    if not cap.isOpened():
        raise SystemExit("Cannot open camera.")

    marked = db.today_status()
    track = Track()
    banner, banner_until = "", 0.0
    enrolling = None          # details of the person being enrolled, or None
    samples = []              # their face captures so far
    frame_no = 0
    last_reload = time.time()
    last_frame, fps = time.time(), 0.0
    print("Camera running.  Q = quit   N = request enrollment for an unknown (live) person")

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frame_no += 1
        now = time.time()
        fps = 0.9 * fps + 0.1 * (1.0 / max(now - last_frame, 0.001))
        last_frame = now

        if now - last_reload > RELOAD_EVERY:
            rec.reload()
            marked = db.today_status()
            last_reload = now

        small = cv2.resize(frame, (0, 0), fx=SCALE, fy=SCALE)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        locations = face_recognition.face_locations(rgb)

        if enrolling is not None:
            # ---- enrollment mode: collect face samples for the new person ----
            for (top, right, bottom, left) in locations:
                t, r, b, l = [int(v / SCALE) for v in (top, right, bottom, left)]
                cv2.rectangle(frame, (l, t), (r, b), (255, 200, 0), 2)
            cv2.putText(frame, f"ENROLLING {enrolling['name']}: SPACE = capture "
                               f"({len(samples)}/{SAMPLES}), ESC = cancel",
                        (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 200, 0), 2)

        elif not locations:
            # the face may vanish for a moment while turning; only start over after a short grace period
            if track.lost_since is None:
                track.lost_since = now
            elif now - track.lost_since > LOST_GRACE:
                track.reset()

        else:
            track.lost_since = None
            loc = max(locations, key=lambda b: (b[2] - b[0]) * (b[1] - b[3]))   # biggest face
            top, right, bottom, left = loc

            # read the eyes and nose at full size, every frame (cheap)
            challenge = track.challenge
            full_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            full_loc = tuple(int(v / SCALE) for v in loc)
            found = face_recognition.face_landmarks(full_rgb, [full_loc])
            landmarks = found[0] if found else None
            frontal = landmarks is not None and abs(yaw_ratio(landmarks) - 0.5) <= FRONTAL

            # who is it? Only look at faces that are straight on: a turned head looks like a different
            # person to the matcher, and that must never restart the challenge.
            id_every = ID_EVERY_BLINK if challenge.step == "blink" else ID_EVERY
            if frontal and frame_no % id_every == 0:
                enc = face_recognition.face_encodings(rgb, [loc])[0]
                emp_id, conf = rec.identify(enc)
                track.vote(emp_id, rec.names.get(emp_id, ""), conf)

            # is it a live person? blink, turn left, turn right
            challenge = track.challenge          # (a changed identity may have started a fresh challenge)
            if challenge.state == "running":
                challenge.update(landmarks, now)

            if challenge.state == "failed":
                if not track.spoof_logged:
                    who = track.name if track.state == "known" else "unidentified"
                    db.log_spoof(f"Failed liveness ({challenge.reason}); identity: {who}",
                                 track.emp_id if track.state == "known" else None)
                    track.spoof_logged = True
                label, color = "SPOOFED - not a live person", RED
            elif challenge.state == "running":
                label, color = challenge.prompt(now), YELLOW
            elif track.state == "checking":
                label, color = "Live person verified. Identifying...", YELLOW
            elif track.state == "unknown" or track.emp_id is None:
                label, color = "UNKNOWN (live person) - press N to request enrollment", ORANGE
            elif track.emp_id in marked:
                label, color = f"{track.name} - {marked[track.emp_id].upper()} (already marked)", GREEN
            else:
                status, _ = db.mark_attendance(track.emp_id, track.conf)
                marked[track.emp_id] = status
                banner = f"{track.name}: marked {status.upper()}"
                banner_until = now + 4
                label, color = f"{track.name} - {status.upper()}", GREEN

            t, r, b, l = [int(v / SCALE) for v in (top, right, bottom, left)]
            cv2.rectangle(frame, (l, t), (r, b), color, 2)
            cv2.putText(frame, label, (l, max(t - 10, 20)), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)

        if now < banner_until:
            cv2.putText(frame, banner, (20, 70), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)
        cv2.putText(frame, f"EAR {track.challenge.blink.last_ear:.2f}   turn {track.challenge.last_yaw:.2f}"
                           f"   {fps:.0f} fps   N = new person   Q = quit",
                    (10, frame.shape[0] - 15), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
        cv2.imshow("SmartAttend (press q to quit)", frame)

        key = cv2.waitKey(1) & 0xFF
        if key == ord("q"):
            break

        if enrolling is None:
            if key == ord("n") and track.challenge.state == "passed" and track.state == "unknown":
                details = ask_details()               # the window pauses while you type in the terminal
                if details:
                    enrolling = details
                    samples = []
                else:
                    banner, banner_until = "Enrollment cancelled", time.time() + 3
                track.reset()
        elif key == KEY_ESC:
            enrolling = None
            banner, banner_until = "Enrollment cancelled", time.time() + 3
        elif key == KEY_SPACE:
            full = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            locs = face_recognition.face_locations(full)
            if len(locs) != 1:
                banner, banner_until = "Exactly one face, please", time.time() + 2
            else:
                samples.append(face_recognition.face_encodings(full, locs)[0])
                if len(samples) >= SAMPLES:
                    template = np.mean(samples, axis=0)
                    dup_id, _ = rec.identify(template)
                    if dup_id is not None:
                        banner = f"This face is already enrolled as {rec.names[dup_id]}"
                    else:
                        newhire.save_request(enrolling["code"], enrolling["name"], enrolling["email"],
                                             enrolling["site"], template)
                        banner = "Request sent to HR for approval. Thank you!"
                    banner_until = time.time() + 6
                    enrolling = None
                    track.reset()

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()