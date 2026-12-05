import os
from dotenv import load_dotenv

load_dotenv()

API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))

# "-100123,-100456" -> [-100123, -100456]
FSUB_CHANNELS = [
    int(x.strip()) for x in os.getenv("FSUB_CHANNELS", "").split(",") if x.strip()
]

TERABOX_COOKIE = os.getenv("TERABOX_COOKIE", "")
FREE_LIMIT = int(os.getenv("FREE_LIMIT", "3"))

MONGO_URI = os.getenv("MONGO_URI", "")
DB_NAME = os.getenv("DB_NAME", "terabox_bot")

SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "YourSupportUsername")

# Premium (manual payment)
UPI_ID = os.getenv("UPI_ID", "yourupi@okaxis")
PRICE_1M = os.getenv("PRICE_1M", "49")
PRICE_3M = os.getenv("PRICE_3M", "99")
PRICE_1Y = os.getenv("PRICE_1Y", "299")

# Cloudflare Worker URL (Render IP ka 403 bypass karne ke liye)
DOWNLOAD_PROXY = os.getenv("DOWNLOAD_PROXY", "").strip()

# Render khud PORT deta hai, local pe 10000
PORT = int(os.getenv("PORT", "10000"))

# 1.95 GB safety cap (Telegram bot limit 2GB)
MAX_SIZE = 1950 * 1024 * 1024
DOWNLOAD_DIR = "downloads"
