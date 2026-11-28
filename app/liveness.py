import time
from collections import deque

import numpy as np

from .config import EAR_THRESHOLD

# ---- blink settings ----
BLINKS_REQUIRED = 1        # set to 2 for a stricter check (the person must blink twice)
DROP_RATIO = 0.90          # an eye counts as closed below 75% of this person's open-eye level
WARMUP_FRAMES = 3        # frames used to learn the open-eye level before any blink can count
MAX_BLINK_SECONDS = 0.8    # a real blink is quick; a long "closed" spell is a tilt or a shake
MAX_NOISE = 0.20           # readings jumping around by more than 20% means a shaking photo, not a face

# ---- head-turn settings ----
STEPS = ["blink", "left", "right"]   # the challenge, in this order
STEP_SECONDS = 10.0         # time allowed for each step
TURN_HIGH = 0.60           # nose this far toward the image's right = the person turned to THEIR left
TURN_LOW = 0.40            # nose this far toward the image's left  = the person turned to THEIR right
TURN_FRAMES = 3            # the turn must be held for this many frames in a row
FLIP_TURN = False          # set to True if "left" and "right" feel swapped on your camera

PROMPTS = {"blink": "BLINK", "left": "TURN HEAD LEFT", "right": "TURN HEAD RIGHT"}


def eye_aspect_ratio(eye):
    """Eye height divided by eye width. Open is about 0.3, closed is much lower."""
    p = np.array(eye, dtype=float)
    vertical = np.linalg.norm(p[1] - p[5]) + np.linalg.norm(p[2] - p[4])
    horizontal = 2.0 * np.linalg.norm(p[0] - p[3])
    return float(vertical / horizontal)


def yaw_ratio(landmarks) -> float:
    """Where the nose sits between the left and right edges of the face: 0.5 = facing the camera.
    A real head has depth, so the nose slides sideways when it turns. A flat photo cannot do that."""
    chin = np.array(landmarks["chin"], dtype=float)
    nose = np.array(landmarks["nose_tip"], dtype=float)
    left, right = chin[:, 0].min(), chin[:, 0].max()
    width = right - left
    if width <= 0:
        return 0.5
    return float((nose[:, 0].mean() - left) / width)


class BlinkDetector:
    """Counts real blinks: a quick, deep dip in eye openness that comes back up."""

    def __init__(self, threshold=EAR_THRESHOLD, drop_ratio=DROP_RATIO, warmup=WARMUP_FRAMES,
                 max_blink_seconds=MAX_BLINK_SECONDS, required=BLINKS_REQUIRED):
        self.threshold = threshold
        self.drop_ratio = drop_ratio
        self.warmup = warmup
        self.max_blink_seconds = max_blink_seconds
        self.required = required
        self.frames = 0
        self.baseline = 0.0
        self.closed_since = None
        self.blinks = 0
        self.last_ear = 0.0
        self.recent = deque(maxlen=15)

    def update(self, landmarks, now=None) -> bool:
        """Feed one frame's landmarks. Returns True once enough real blinks have been seen."""
        now = time.time() if now is None else now
        ear = (eye_aspect_ratio(landmarks["left_eye"]) +
               eye_aspect_ratio(landmarks["right_eye"])) / 2
        self.last_ear = ear
        self.frames += 1
        self.recent.append(ear)
        if self.baseline == 0.0:
            self.baseline = ear

        closed_now = ear < self.threshold or ear < self.baseline * self.drop_ratio
        if not closed_now:
            # the open-eye level follows slow drifts (head tilt, distance) but ignores blinks
            self.baseline = 0.9 * self.baseline + 0.1 * ear

        if self.frames <= self.warmup:         # still learning what "open" looks like
            self.closed_since = None
            return False

        if closed_now:
            if self.closed_since is None:
                self.closed_since = now
        elif self.closed_since is not None:
            if now - self.closed_since <= self.max_blink_seconds and not self._shaky():
                self.blinks += 1
            self.closed_since = None
        return self.blinks >= self.required

    def _shaky(self) -> bool:
        """True if the readings are too unsteady to trust (a hand-held photo, not a face).
        Uses the median, so the quick dip of a real blink does not count as 'unsteady'."""
        if len(self.recent) < 8 or self.baseline <= 0:
            return False
        values = np.array(self.recent)
        spread = 1.4826 * float(np.median(np.abs(values - np.median(values))))
        return bool(spread / self.baseline > MAX_NOISE)


class LivenessChallenge:
    """Asks the person, step by step, to blink, turn left, turn right.
    state: 'running' -> 'passed' or 'failed' (a photo or screen cannot complete it)."""

    def __init__(self, steps=None, step_seconds=STEP_SECONDS):
        self.steps = list(steps or STEPS)
        self.step_seconds = step_seconds
        self.index = 0
        self.state = "running"
        self.reason = ""
        self.step_started = time.time()
        self.blink = BlinkDetector()
        self.turn_frames = 0
        self.last_yaw = 0.5

    @property
    def step(self) -> str:
        return self.steps[self.index] if self.state == "running" else ""

    def prompt(self, now=None) -> str:
        now = time.time() if now is None else now
        left = max(0, int(self.step_seconds - (now - self.step_started)) + 1)
        return f"Step {self.index + 1}/{len(self.steps)}: {PROMPTS[self.step]} ({left}s)"

    def update(self, landmarks=None, now=None) -> str:
        """Call once per frame. landmarks may be None if none were found (the clock still runs)."""
        if self.state != "running":
            return self.state
        now = time.time() if now is None else now
        step = self.step
        done = False

        if landmarks is not None:
            self.last_yaw = yaw_ratio(landmarks)
            if step == "blink":
                done = self.blink.update(landmarks, now)
            else:
                toward_high = (step == "left") != FLIP_TURN
                hit = self.last_yaw >= TURN_HIGH if toward_high else self.last_yaw <= TURN_LOW
                self.turn_frames = self.turn_frames + 1 if hit else 0
                done = self.turn_frames >= TURN_FRAMES

        if done:
            self.index += 1
            self.turn_frames = 0
            self.step_started = now
            if self.index >= len(self.steps):
                self.state = "passed"
        elif now - self.step_started > self.step_seconds:
            self.state = "failed"
            self.reason = f"no {PROMPTS[step].lower()}"
        return self.state