TeraBox Downloader Bot (Render + MongoDB)

TeraBox link bhejo, video/photo Telegram me seedha milegi. 2GB tak.

Features
• Video / photo / document download
• Force subscribe (multiple channels)
• Daily free limit + premium system
• Cache (same link dobara instant)
• /cancel se download rokna
• Admin: /stats, /addpremium, /removepremium, /broadcast

Env Variables
Key	Kahan se
API_ID, API_HASH	my.telegram.org
BOT_TOKEN	@BotFather
OWNER_ID	@userinfobot se apna numeric ID
FSUB_CHANNELS	-100xxx,-100yyy (bot admin ho)
TERABOX_COOKIE	ndus=VALUE;
MONGO_URI	MongoDB Atlas connection string
DB_NAME	terabox_bot
FREE_LIMIT	3
SUPPORT_USERNAME	bina @ ke

Deploy
1. MongoDB Atlas pe free cluster banao, URI copy karo
2. Ye repo GitHub pe push karo
3. Render -> New Web Service -> repo connect -> env vars daalo
4. cron-job.org se har 10 min Render URL ping karo (keep-alive)

Local run
pip install -r requirements.txt
cp .env.example .env   (values bharo)
python bot.py
