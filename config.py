import os
from dotenv import load_dotenv

load_dotenv()


def _int_env(key, default):
    """Safely parse integers, ignoring empty strings."""
    val = os.getenv(key)
    if val is None or str(val).strip() == "":
        return default
    try:
        return int(val)
    except ValueError:
        return default


API_ID = _int_env("API_ID", 0)
API_HASH = os.getenv("API_HASH", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = _int_env("OWNER_ID", 0)

FSUB_CHANNELS = [
    int(x.strip()) for x in os.getenv("FSUB_CHANNELS", "").split(",") if x.strip()
]

TERABOX_COOKIE = os.getenv("TERABOX_COOKIE", "").strip()
FREE_LIMIT = _int_env("FREE_LIMIT", 3)

MONGO_URI = os.getenv("MONGO_URI", "").strip()
DB_NAME = os.getenv("DB_NAME", "terabox_bot")

SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "YourSupportUsername")

UPI_ID = os.getenv("UPI_ID", "yourupi@okaxis").strip()
PRICE_1M = os.getenv("PRICE_1M", "49")
PRICE_3M = os.getenv("PRICE_3M", "99")
PRICE_1Y = os.getenv("PRICE_1Y", "299")

# Cloudflare Worker / proxy (optional)
DOWNLOAD_PROXY = os.getenv("DOWNLOAD_PROXY", "").strip()

# Daily-reset timezone, minutes east of UTC (330 = IST)
TZ_OFFSET_MIN = _int_env("TZ_OFFSET_MIN", 330)

# Safely parse PORT (Render provides it, but we guard against blanks)
PORT = _int_env("PORT", 10000)

MAX_SIZE = 1950 * 1024 * 1024
DOWNLOAD_DIR = "downloads"
