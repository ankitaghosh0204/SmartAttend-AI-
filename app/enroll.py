import argparse

import cv2
import face_recognition
import numpy as np

from . import db

SAMPLES = 5


def capture_from_webcam(camera=0):
    cap = cv2.VideoCapture(camera)
    if not cap.isOpened():
        raise SystemExit("Cannot open camera.")
    encodings = []
    while len(encodings) < SAMPLES:
        ok, frame = cap.read()
        if not ok:
            break
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        locs = face_recognition.face_locations(rgb)

        view = frame.copy()
        for (top, right, bottom, left) in locs:
            cv2.rectangle(view, (left, top), (right, bottom), (0, 255, 0), 2)
        cv2.putText(view, f"Captured {len(encodings)}/{SAMPLES}   SPACE = capture   Q = cancel",
                    (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        cv2.imshow("Enroll", view)

        key = cv2.waitKey(1) & 0xFF
        if key == ord("q"):
            break
        if key == 32:  # SPACE
            if len(locs) != 1:
                print("Need exactly one face in the frame.")
                continue
            encodings.append(face_recognition.face_encodings(rgb, locs)[0])
            print(f"Captured {len(encodings)}/{SAMPLES}")

    cap.release()
    cv2.destroyAllWindows()
    # Average several captures -> a more stable face template
    return np.mean(encodings, axis=0) if len(encodings) == SAMPLES else None


def main():
    p = argparse.ArgumentParser(description="Enroll an employee (consent required)")
    p.add_argument("--code", required=True, help="employee code, e.g. E001")
    p.add_argument("--name", required=True)
    p.add_argument("--email", required=True)
    p.add_argument("--site", default="Head Office", help="client site / location")
    args = p.parse_args()

    print("\nCONSENT: Your face will be converted to a numeric template and stored "
          "encrypted, only to mark your attendance. No photos are saved. "
          "You can ask HR to delete it at any time.")
    if input("Type YES to confirm the employee agrees: ").strip().upper() != "YES":
        raise SystemExit("No consent given. Nothing was saved.")

    template = capture_from_webcam()
    if template is None:
        raise SystemExit("Enrollment cancelled. Nothing was saved.")

    db.init_db()
    db.upsert_employee(args.code, args.name, args.email, args.site,
                       consent=True, encoding=template)
    print(f"Enrolled {args.name} ({args.code}).")


if __name__ == "__main__":
    main()