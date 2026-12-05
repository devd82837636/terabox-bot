import os
from dotenv import load_dotenv

load_dotenv()

API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))

FSUB_CHANNELS = [
    int(x.strip()) for x in os.getenv("FSUB_CHANNELS", "").split(",") if x.strip()
]

TERABOX_COOKIE = os.getenv("TERABOX_COOKIE", "").strip()
FREE_LIMIT = int(os.getenv("FREE_LIMIT", "3"))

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
TZ_OFFSET_MIN = int(os.getenv("TZ_OFFSET_MIN", "330"))

PORT = int(os.getenv("PORT", "10000"))

MAX_SIZE = 1950 * 1024 * 1024
DOWNLOAD_DIR = "downloads"
