import os

from dotenv import load_dotenv

load_dotenv()


def _get(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


BASE_URL = _get("BASE_URL", "http://localhost:8000").rstrip("/")
GOOGLE_CLIENT_ID = _get("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = _get("GOOGLE_CLIENT_SECRET")
TELEGRAM_BOT_TOKEN = _get("TELEGRAM_BOT_TOKEN")
TELEGRAM_BOT_USERNAME = _get("TELEGRAM_BOT_USERNAME")
GROQ_API_KEY = _get("GROQ_API_KEY")
GROQ_MODEL = _get("GROQ_MODEL", "openai/gpt-oss-120b")
SECRET_KEY = _get("SECRET_KEY", "dev-only-change-me")
TOKEN_ENCRYPTION_KEY = _get("TOKEN_ENCRYPTION_KEY")
DB_PATH = _get("DB_PATH", "data/app.db")
POLL_SECONDS = int(_get("POLL_SECONDS", "60"))
# Public address of the separately hosted website (frontend). Used for CORS and for redirects after sign-in.
# Several origins may be given, comma separated. Empty = the backend serves its own simple pages only.
FRONTEND_URL = _get("FRONTEND_URL").split(",")[0].strip().rstrip("/")
FRONTEND_ORIGINS = [o.strip().rstrip("/") for o in _get("FRONTEND_URL").split(",") if o.strip()]
# Pilot cap. Google allows ~100 users for an unverified app. 0 = no cap.
MAX_USERS = int(_get("MAX_USERS", "90"))
# An email that keeps failing is retried this many cycles, then skipped so it cannot block the inbox.
MAX_EMAIL_RETRIES = int(_get("MAX_EMAIL_RETRIES", "3"))

IS_PRODUCTION = BASE_URL.startswith("https://")
if IS_PRODUCTION:
    # Refuse to run publicly with a guessable session key or without the token-encryption key.
    if SECRET_KEY == "dev-only-change-me" or len(SECRET_KEY) < 32:
        raise RuntimeError("SECRET_KEY must be set to a random value of at least 32 characters in production")
    if not TOKEN_ENCRYPTION_KEY:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY must be set in production")

# Read-only inbox access; no send/modify/delete.
GOOGLE_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/gmail.readonly",
]

# Email text sent to the model is capped to keep cost and exposure low.
MAX_BODY_CHARS = 8000
LINK_CODE_TTL_SECONDS = 600
MARKER_RETENTION_DAYS = 60
