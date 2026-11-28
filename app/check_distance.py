"""Diagnostic: shows, for every face the camera sees, how far it is from the enrolled faces."""
import cv2
import face_recognition

from .config import CAMERA_INDEX, MATCH_TOLERANCE
from .recognizer import Recognizer


def main():
    rec = Recognizer()
    if rec.empty:
        raise SystemExit("Nobody is enrolled yet.")
    cap = cv2.VideoCapture(CAMERA_INDEX)
    if not cap.isOpened():
        raise SystemExit("Cannot open camera.")
    print(f"Match limit (MATCH_TOLERANCE) = {MATCH_TOLERANCE}. Press q in the window to quit.")

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        locations = face_recognition.face_locations(rgb)
        encodings = face_recognition.face_encodings(rgb, locations)
        cv2.putText(frame, f"faces found: {len(locations)}", (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)

        for (top, right, bottom, left), enc in zip(locations, encodings):
            distance = float(face_recognition.face_distance(rec.vecs, enc).min())
            is_match = distance <= MATCH_TOLERANCE
            color = (0, 255, 0) if is_match else (0, 0, 255)
            text = f"distance {distance:.2f} -> {'MATCH' if is_match else 'UNKNOWN'}"
            cv2.rectangle(frame, (left, top), (right, bottom), color, 2)
            cv2.putText(frame, text, (left, max(top - 10, 20)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)

        cv2.imshow("Distance check (press q)", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()