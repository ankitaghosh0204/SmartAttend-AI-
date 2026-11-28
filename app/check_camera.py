import cv2
import face_recognition

cap = cv2.VideoCapture(0)
if not cap.isOpened():
    raise SystemExit("Cannot open camera. Try VideoCapture(1) or close other apps using the webcam.")

while True:
    ok, frame = cap.read()
    if not ok:
        break

    # Work on a half-size copy: faster detection, same result
    small = cv2.resize(frame, (0, 0), fx=0.5, fy=0.5)
    # OpenCV gives BGR colours, face_recognition expects RGB
    rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)

    for (top, right, bottom, left) in face_recognition.face_locations(rgb):
        # multiply by 2 to draw on the full-size frame
        cv2.rectangle(frame, (left * 2, top * 2), (right * 2, bottom * 2), (0, 255, 0), 2)

    cv2.imshow("SmartAttend - camera check (press q to quit)", frame)
    if cv2.waitKey(1) & 0xFF == ord("q"):
        break

cap.release()
cv2.destroyAllWindows()