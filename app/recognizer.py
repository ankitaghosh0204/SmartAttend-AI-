import face_recognition
import numpy as np

from . import db
from .config import MATCH_TOLERANCE


class Recognizer:
    def __init__(self):
        self.reload()

    def reload(self):
        people = db.employees_with_encodings()
        self.ids = [p["id"] for p in people]
        self.names = {p["id"]: p["name"] for p in people}
        self.vecs = np.array([p["vec"] for p in people])

    @property
    def empty(self):
        return len(self.ids) == 0

    def identify(self, encoding):
        """Returns (employee_id, confidence) or (None, 0.0) if nobody matches."""
        if self.empty:
            return None, 0.0
        # distance = how different two faces are (0 = identical)
        distances = face_recognition.face_distance(self.vecs, encoding)
        best = int(np.argmin(distances))
        if distances[best] <= MATCH_TOLERANCE:
            return self.ids[best], float(1 - distances[best])
        return None, 0.0