# TeraBox Downloader Bot

Telegram bot — TeraBox link bhejo, video/photo/document seedha Telegram me milegi (2GB tak).

## Features
- Video / photo / document download
- Force subscribe (multi-channel)
- Daily free limit + manual UPI premium
- MongoDB file-id cache (same link = instant)
- `/cancel` to stop a running download
- Admin: /stats, /addpremium, /removepremium, /premiumlist, /broadcast

## Files
- `bot.py` — Telegram handlers, pipeline, health server
- `terabox.py` — link detection + TeraboxDL & wdzone extractors + downloader
- `config.py` — env vars
- `database.py` — MongoDB (motor)
- `render.yaml`, `requirements.txt`, `.env.example`

## Env Variables

| Key | Required | Where to get |
|---|---|---|
| `API_ID` | ✅ | my.telegram.org |
| `API_HASH` | ✅ | my.telegram.org |
| `BOT_TOKEN` | ✅ | @BotFather |
| `OWNER_ID` | ✅ | @userinfobot (numeric) |
| `MONGO_URI` | ✅ | MongoDB Atlas |
| `TERABOX_COOKIE` | recommended | Browser → terabox.com → F12 → Cookies → `ndus` value |
| `DB_NAME` | default `terabox_bot` | — |
| `FREE_LIMIT` | default `3` | — |
| `SUPPORT_USERNAME` | ✅ | without `@` |
| `UPI_ID` | for payments | your UPI |
| `PRICE_1M / 3M / 1Y` | default 49/99/299 | — |
| `FSUB_CHANNELS` | optional | `-100xxx,-100yyy` (bot must be admin) |
| `DOWNLOAD_PROXY` | optional | Cloudflare Worker URL |
| `TZ_OFFSET_MIN` | default `330` (IST) | — |
| `PYTHON_VERSION` | `3.11.9` | — |
| `PYTHONUNBUFFERED` | `1` | — |

## Deploy (Render)
1. Push to GitHub
2. Render → New → Web Service → connect repo
3. Add all env vars
4. Deploy

## Keep-alive
cron-job.org → every 10 min → GET your Render URL
