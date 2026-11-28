"""Diagnostic: shows exactly what the blink detector sees, so it can be tuned for your camera."""
import time
from collections import deque

import cv2
import face_recognition

from .config import CAMERA_INDEX
from .liveness import BlinkDetector

SCALE = 0.5


def main():
    cap = cv2.VideoCapture(CAMERA_INDEX)
    if not cap.isOpened():
        raise SystemExit("Cannot open camera.")
    detector = BlinkDetector()
    history = deque()            # (time, ear) for the last 3 seconds
    last, fps = time.time(), 0.0
    print("Blink check running. Blink naturally, then hold a photo up. Press q to quit.")

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        now = time.time()
        fps = 0.9 * fps + 0.1 * (1.0 / max(now - last, 0.001))
        last = now

        small = cv2.resize(frame, (0, 0), fx=SCALE, fy=SCALE)
        rgb_small = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        locations = face_recognition.face_locations(rgb_small)

        lines = ["no face found"]
        if locations:
            loc = max(locations, key=lambda b: (b[2] - b[0]) * (b[1] - b[3]))
            full_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            full_loc = tuple(int(v / SCALE) for v in loc)
            landmarks = face_recognition.face_landmarks(full_rgb, [full_loc])
            if landmarks:
                detector.update(landmarks[0])
                history.append((now, detector.last_ear))
                while history and now - history[0][0] > 3:
                    history.popleft()
                values = [e for _, e in history]
                if detector.frames <= detector.warmup:
                    state = "learning your open eyes..."
                elif detector.closed_since is not None:
                    state = "EYES CLOSED"
                else:
                    state = "eyes open"
                lines = [
                    f"EAR now {detector.last_ear:.2f}   open level {detector.baseline:.2f}",
                    f"last 3 s: lowest {min(values):.2f}  highest {max(values):.2f}",
                    f"state: {state}   shaky: {'YES' if detector._shaky() else 'no'}",
                    f"blinks counted: {detector.blinks}   camera speed: {fps:.0f} fps",
                ]
                t, r, b, l = [int(v / SCALE) for v in loc]
                cv2.rectangle(frame, (l, t), (r, b), (0, 255, 0), 2)
        else:
            detector = BlinkDetector()
            history.clear()

        for i, text in enumerate(lines):
            cv2.putText(frame, text, (10, 30 + 30 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
        cv2.imshow("Blink check (press q)", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()