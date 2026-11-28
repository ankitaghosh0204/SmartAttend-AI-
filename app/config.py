import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")          # fine if .env doesn't exist yet

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "smartattend.db"

# Optional: your own encryption key. If empty, one is generated automatically.
FACE_DATA_KEY = os.getenv("FACE_DATA_KEY", "").strip()
OFFICE_START = os.getenv("OFFICE_START", "09:30")
GRACE_MINUTES = int(os.getenv("GRACE_MINUTES", "10"))
CAMERA_INDEX = int(os.getenv("CAMERA_INDEX", "0"))
MATCH_TOLERANCE = float(os.getenv("MATCH_TOLERANCE", "0.5"))
LIVENESS_TIMEOUT = float(os.getenv("LIVENESS_TIMEOUT", "8"))   # seconds to blink before rejection
EAR_THRESHOLD = float(os.getenv("EAR_THRESHOLD", "0.17"))      # below this = eye closed
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip().strip("\"'").replace("models/", "")
GEMINI_FALLBACKS = [m.strip().strip("\"'").replace("models/", "") for m in
                    os.getenv("GEMINI_FALLBACKS", "gemini-3.7-flash,gemini-3.5-flash,gemini-3.5-flash-lite").split(",")
                    if m.strip()]
REPORTS_DIR = DATA_DIR / "reports"
REPORTS_DIR.mkdir(exist_ok=True)
MANAGER_EMAIL = os.getenv("MANAGER_EMAIL", "manager@example.com")
SEND_REAL_EMAIL = os.getenv("SEND_REAL_EMAIL", "false").strip().lower() in ("1", "true", "yes")
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
FROM_EMAIL = os.getenv("FROM_EMAIL", "")
SERIOUS_ABSENCES = 3
MANAGER_PASSWORD = os.getenv("MANAGER_PASSWORD", "").strip()