import os
import re
import time
import asyncio
import logging

from aiohttp import web
from pyrogram import Client, filters, idle
from pyrogram.enums import ChatMemberStatus, ParseMode
from pyrogram.types import (
    InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup,
)

import config
import database as db
import terabox

# Logging Setup (Taaki Render logs me sab dikhe)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logging.getLogger("pyrogram").setLevel(logging.WARNING)

# skip_updates=True (Zaroori hai taaki pending messages clear ho jayein)
app = Client(
    "terabox_bot",
    api_id=config.API_ID,
    api_hash=config.API_HASH,
    bot_token=config.BOT_TOKEN,
    in_memory=True,
    skip_updates=True
)

MENU = ReplyKeyboardMarkup(
    [["⬇️ Download video"],
     ["🧑‍💻 My plan", "☎️ Contact us"],
     ["📝 Paid Promotions"]],
    resize_keyboard=True,
)

PLANS_BTN = InlineKeyboardMarkup(
    [[InlineKeyboardButton("✨ Check Plans ✨", callback_data="plans")]]
)

VIDEO_EXT = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".3gp", ".flv", ".ts")
PHOTO_EXT = (".jpg", ".jpeg", ".png", ".webp")

waiting_payment = set()
active_tasks = {}


# ============ helpers ============
def human(n):
    n = float(n or 0)
    for u in ["B", "KB", "MB", "GB"]:
        if n < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def safe_name(name):
    name = re.sub(r"[\\/:*?\"<>|\n\r\t]", "_", str(name or "file")).strip()
    return name[:150] or "file"


def fmt_date(ts):
    return time.strftime("%d %b %Y", time.localtime(ts))


async def safe_edit(msg, text):
    try:
        await msg.edit(text, parse_mode=ParseMode.DISABLED)
    except Exception:
        pass


async def safe_delete(msg):
    try:
        await msg.delete()
    except Exception:
        pass


def make_progress(status, fname, label):
    last = [0.0]

    async def _prog(done, total):
        now = time.time()
        if now - last[0] < 5:
            return
        last[0] = now
        pct = done * 100 // total if total else 0
        await safe_edit(
            status, f"{label}\n📁 {fname}\n{pct}% • {human(done)} / {human(total)}"
        )

    return _prog


# ============ force subscribe ============
async def channel_link(ch):
    try:
        chat = await app.get_chat(ch)
        if chat.username:
            return f"https://t.me/{chat.username}"
        if chat.invite_link:
            return chat.invite_link
        return await app.export_chat_invite_link(ch)
    except Exception as e:
        print(f"FSUB link error {ch}: {e}", flush=True)
        return None


async def check_fsub(user_id):
    pending = []
    for ch in config.FSUB_CHANNELS:
        try:
            m = await app.get_chat_member(ch, user_id)
            if m.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED):
                if await channel_link(ch):
                    pending.append(ch)
        except Exception as e:
            print(f"FSUB check fail {ch}: {e}", flush=True)
    return pending


async def fsub_guard(message):
    if not config.FSUB_CHANNELS:
        return True
    pending = await check_fsub(message.from_user.id)
    if not pending:
        return True
    buttons = []
    for ch in pending:
        link = await channel_link(ch)
        if link:
            buttons.append([InlineKeyboardButton("📢 Join Channel", url=link)])
    if not buttons:
        return True
    buttons.append([InlineKeyboardButton("✅ Joined", callback_data="check_fsub")])
    await message.reply(
        "आपको इस बॉट का उपयोग करने से पहले नीचे दिए गए चैनल्स को जॉइन करना होगा 👇",
        reply_markup=InlineKeyboardMarkup(buttons),
    )
    return False


# ============ user commands ============
@app.on_message(filters.command("start") & filters.private)
async def start_cmd(_, m):
    print(f"🔥 /start received from {m.from_user.id}", flush=True) # <--- CHECK LOGS
    await db.add_user(m.from_user.id)
    await m.reply(
        f"👋 नमस्ते {m.from_user.first_name}!\n\n"
        "मैं TeraBox Video & Photo Downloader बॉट हूँ।\n"
        "कोई भी TeraBox लिंक भेजें, मैं फ़ाइल यहीं भेज दूँगा।\n"
        "HD क्वालिटी, 2GB तक। 🚀",
        reply_markup=MENU,
    )


@app.on_message(filters.command("help") & filters.private)
async def help_cmd(_, m):
    await m.reply(
        "📖 कैसे इस्तेमाल करें\n"
        "1. TeraBox लिंक कॉपी करें\n"
        "2. यहाँ भेजें\n"
        "3. फ़ाइल का इंतज़ार करें\n\n"
        f"🆓 फ्री लिमिट: रोज़ {config.FREE_LIMIT} डाउनलोड\n\n"
        "/plan - अपना प्लान देखें\n"
        "/cancel - चालू डाउनलोड रोकें\n"
        "/privacy - प्राइवेसी पॉलिसी"
    )


@app.on_message(filters.command("privacy") & filters.private)
async def privacy_cmd(_, m):
    await m.reply(
        "🔒 Privacy Policy\n\n"
        "• हम सिर्फ आपका Telegram ID और डाउनलोड काउंट स्टोर करते हैं।\n"
        "• फ़ाइलें भेजने के बाद सर्वर से तुरंत डिलीट हो जाती हैं।\n"
        "• कोई डेटा किसी तीसरे पक्ष को नहीं दिया जाता।"
    )


@app.on_message(filters.command("plan") & filters.private)
async def plan_cmd(_, m):
    await send_plan(m.from_user.id, m)


async def send_plan(user_id, m):
    await db.add_user(user_id)
    u = await db.get_user(user_id)
    prem = await db.is_premium(user_id)
    rem = await db.remaining(user_id, config.FREE_LIMIT)
    rem_txt = "Unlimited ✨" if rem is None else f"{rem}/{config.FREE_LIMIT}"
    expiry = ""
    if prem and u:
        expiry = f"\n📅 Valid till: {fmt_date(u.get('premium_until', 0))}"
    await m.reply(
        "🧑‍💻 My Plan\n\n"
        f"🆔 Your ID: {user_id}\n"
        f"Premium Member: {'✅' if prem else '❌'}{expiry}\n"
        f"Free limit: Remaining {rem_txt} downloads\n"
        f"Total files downloaded: {u.get('total_dl', 0) if u else 0}",
        reply_markup=PLANS_BTN,
    )


@app.on_message(filters.command("cancel") & filters.private)
async def cancel_cmd(_, m):
    t = active_tasks.get(m.from_user.id)
    if t and not t.done():
        t.cancel()
        await m.reply("🛑 डाउनलोड रद्द कर दिया गया।")
    else:
        await m.reply("कोई डाउनलोड चालू नहीं है।")


# ============ menu buttons ============
@app.on_message(filters.private & filters.regex(r"^🧑‍💻 My plan$"))
async def my_plan_btn(_, m):
    await send_plan(m.from_user.id, m)


@app.on_message(filters.private & filters.regex(r"^⬇️ Download video$"))
async def dl_btn(_, m):
    await m.reply("📥 अपना TeraBox लिंक यहाँ भेजें।")


@app.on_message(filters.private & filters.regex(r"^☎️ Contact us$"))
async def contact_btn(_, m):
    await m.reply(f"☎️ सहायता के लिए: @{config.SUPPORT_USERNAME}")


@app.on_message(filters.private & filters.regex(r"^📝 Paid Promotions$"))
async def promo_btn(_, m):
    await m.reply(f"📝 Paid promotion के लिए संपर्क करें: @{config.SUPPORT_USERNAME}")


# ============ callbacks ============
@app.on_callback_query(filters.regex("^check_fsub$"))
async def cb_fsub(_, q):
    if await check_fsub(q.from_user.id):
        await q.answer("अभी भी सारे चैनल जॉइन नहीं हुए ❌", show_alert=True)
    else:
        await q.answer("धन्यवाद! अब लिंक भेजें ✅", show_alert=True)
        await safe_delete(q.message)


@app.on_callback_query(filters.regex("^plans$"))
async def cb_plans(_, q):
    await q.message.reply(
        "✨ Premium Plans\n\n"
        f"• 1 महीना - ₹{config.PRICE_1M}\n"
        f"• 3 महीने - ₹{config.PRICE_3M}\n"
        f"• 1 साल - ₹{config.PRICE_1Y}\n\n"
        "✅ Unlimited downloads\n"
        "✅ कोई डेली लिमिट नहीं",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("💳 Buy Premium", callback_data="buy_premium")],
            [InlineKeyboardButton("☎️ Support", url=f"https://t.me/{config.SUPPORT_USERNAME}")],
        ]),
    )
    await q.answer()


@app.on_callback_query(filters.regex("^buy_premium$"))
async def cb_buy(_, q):
    waiting_payment.add(q.from_user.id)
    await q.message.reply(
        "💳 Payment कैसे करें\n\n"
        f"UPI ID: {config.UPI_ID}\n\n"
        f"• 1 महीना - ₹{config.PRICE_1M}\n"
        f"• 3 महीने - ₹{config.PRICE_3M}\n"
        f"• 1 साल - ₹{config.PRICE_1Y}\n\n"
        "1️⃣ ऊपर दिए UPI पर पैसे भेजें\n"
        "2️⃣ Payment का screenshot इसी चैट में भेजें\n"
        "3️⃣ Verify होते ही आपका Premium चालू हो जाएगा ✅"
    )
    await q.answer()


# ============ payment proof → owner ============
@app.on_message(filters.photo & filters.private)
async def payment_proof(_, m):
    uid = m.from_user.id
    if uid == config.OWNER_ID:
        return
    if uid not in waiting_payment:
        await m.reply("Premium लेने के लिए पहले /plan → Check Plans → Buy Premium दबाएँ।")
        return

    await db.add_user(uid)
    waiting_payment.discard(uid)
    await m.reply("✅ Screenshot मिल गया! Admin verify कर रहे हैं, थोड़ा इंतज़ार करें 🙏")

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ 1 Month", callback_data=f"ap_{uid}_30"),
         InlineKeyboardButton("✅ 3 Months", callback_data=f"ap_{uid}_90")],
        [InlineKeyboardButton("✅ 1 Year", callback_data=f"ap_{uid}_365")],
        [InlineKeyboardButton("❌ Reject", callback_data=f"rj_{uid}")],
    ])
    try:
        await m.copy(
            config.OWNER_ID,
            caption=(
                "💰 Payment Proof\n\n"
                f"👤 User: {m.from_user.first_name}\n"
                f"🆔 ID: {uid}\n"
                f"📛 Username: @{m.from_user.username or 'none'}"
            ),
            parse_mode=ParseMode.DISABLED,
            reply_markup=kb,
        )
    except Exception as e:
        print(f"Owner ko proof nahi gaya: {e}", flush=True)


@app.on_callback_query(filters.regex(r"^ap_(\d+)_(\d+)$"))
async def cb_approve(_, q):
    if q.from_user.id != config.OWNER_ID:
        return await q.answer("सिर्फ owner के लिए।", show_alert=True)
    uid = int(q.matches[0].group(1))
    days = int(q.matches[0].group(2))
    await db.add_user(uid)
    until = await db.set_premium(uid, days)
    try:
        await app.send_message(
            uid,
            "🎉 Premium Activated!\n\n"
            f"⏳ Validity: {days} दिन\n"
            f"📅 Valid till: {fmt_date(until)}\n"
            "♾ अब unlimited downloads कर सकते हैं। धन्यवाद ❤️"
        )
    except Exception:
        pass
    try:
        await q.edit_message_caption(
            (q.message.caption or "") + f"\n\n✅ APPROVED: {days} days (till {fmt_date(until)})",
            parse_mode=ParseMode.DISABLED,
        )
    except Exception:
        pass
    await q.answer("Premium de diya ✅")


@app.on_callback_query(filters.regex(r"^rj_(\d+)$"))
async def cb_reject(_, q):
    if q.from_user.id != config.OWNER_ID:
        return await q.answer("सिर्फ owner के लिए।", show_alert=True)
    uid = int(q.matches[0].group(1))
    try:
        await app.send_message(
            uid,
            "❌ आपका payment verify नहीं हो पाया।\n"
            f"कृपया @{config.SUPPORT_USERNAME} से संपर्क करें।"
        )
    except Exception:
        pass
    try:
        await q.edit_message_caption(
            (q.message.caption or "") + "\n\n❌ REJECTED",
            parse_mode=ParseMode.DISABLED,
        )
    except Exception:
        pass
    await q.answer("Reject kar diya")


# ============ admin commands ============
@app.on_message(filters.command("stats") & filters.user(config.OWNER_ID))
async def stats_cmd(_, m):
    total, prem, dls = await db.stats()
    await m.reply(f"📊 Users: {total}\n💎 Premium: {prem}\n⬇️ Downloads: {dls}")


@app.on_message(filters.command("addpremium") & filters.user(config.OWNER_ID))
async def addprem_cmd(_, m):
    try:
        _, uid, days = m.text.split()
        uid, days = int(uid), int(days)
    except Exception:
        return await m.reply("Usage: /addpremium <user_id> <days>")
    await db.add_user(uid)
    until = await db.set_premium(uid, days)
    await m.reply(f"✅ {uid} को {days} दिन का premium मिला (till {fmt_date(until)}).")
    try:
        await app.send_message(
            uid, f"🎉 आपको {days} दिन का Premium मिल गया!\n📅 Valid till: {fmt_date(until)}"
        )
    except Exception:
        pass


@app.on_message(filters.command("removepremium") & filters.user(config.OWNER_ID))
async def remprem_cmd(_, m):
    try:
        _, uid = m.text.split()
        uid = int(uid)
    except Exception:
        return await m.reply("Usage: /removepremium <user_id>")
    await db.remove_premium(uid)
    await m.reply(f"✅ {uid} का premium हटा दिया।")


@app.on_message(filters.command("premiumlist") & filters.user(config.OWNER_ID))
async def premlist_cmd(_, m):
    rows = await db.premium_users()
    if not rows:
        return await m.reply("कोई premium user नहीं है।")
    txt = f"💎 Premium Users ({len(rows)})\n\n"
    for uid, until in rows:
        txt += f"• {uid} till {fmt_date(until)}\n"
    await m.reply(txt[:4000])


@app.on_message(filters.command("broadcast") & filters.user(config.OWNER_ID) & filters.reply)
async def broadcast_cmd(_, m):
    ids = await db.all_user_ids()
    ok = fail = 0
    status = await m.reply(f"📣 Broadcasting to {len(ids)} users...")
    for uid in ids:
        try:
            await m.reply_to_message.copy(uid)
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    await safe_edit(status, f"✅ Sent: {ok}\n❌ Failed: {fail}")


# ============ link handler ============
@app.on_message(filters.text & filters.private & ~filters.regex(r"^/"))
async def handle_link(_, m):
    link = terabox.find_link(m.text)
    if not link:
        return
    uid = m.from_user.id
    await db.add_user(uid)

    if not await fsub_guard(m):
        return

    rem = await db.remaining(uid, config.FREE_LIMIT)
    if rem == 0:
        await m.reply(
            "🚫 आपकी आज की फ्री लिमिट खत्म हो गई।\nUnlimited के लिए Premium लें 👇",
            reply_markup=PLANS_BTN,
        )
        return

    t = active_tasks.get(uid)
    if t and not t.done():
        await m.reply("⏳ पहले वाला डाउनलोड चल रहा है। रोकने के लिए /cancel भेजें।")
        return

    active_tasks[uid] = asyncio.create_task(process(m, link))


async def send_cached(m, cached):
    cap = "⚡ Fast delivery"
    try:
        if cached["file_type"] == "video":
            await m.reply_video(cached["file_id"], caption=cap)
        elif cached["file_type"] == "photo":
            await m.reply_photo(cached["file_id"], caption=cap)
        else:
            await m.reply_document(cached["file_id"], caption=cap)
        return True
    except Exception as e:
        print(f"Cache send fail: {e}", flush=True)
        return False


async def upload(m, path, fname, status):
    prog = make_progress(status, fname, "📤 Uploading")
    cap = f"✅ {fname}"
    low = fname.lower()

    if low.endswith(VIDEO_EXT):
        sent = await m.reply_video(
            path, caption=cap, parse_mode=ParseMode.DISABLED,
            supports_streaming=True, progress=prog,
        )
        return "video", sent.video.file_id

    if low.endswith(PHOTO_EXT):
        try:
            sent = await m.reply_photo(
                path, caption=cap, parse_mode=ParseMode.DISABLED, progress=prog,
            )
            return "photo", sent.photo.file_id
        except Exception as e:
            print(f"Photo fail, document bhej rahe hain: {e}", flush=True)
            sent = await m.reply_document(
                path, caption=cap, parse_mode=ParseMode.DISABLED,
            )
            return "doc", sent.document.file_id

    sent = await m.reply_document(
        path, caption=cap, parse_mode=ParseMode.DISABLED, progress=prog,
    )
    return "doc", sent.document.file_id


async def process(m, link):
    uid = m.from_user.id
    status = await m.reply("🔎 लिंक चेक कर रहा हूँ...")
    ck = terabox.cache_key(link)
    path = None

    try:
        cached = await db.get_cache(ck)
        if cached:
            if await send_cached(m, cached):
                await db.consume(uid)
                await safe_delete(status)
                return
            await db.delete_cache(ck)

        files = await terabox.get_files(link, config.TERABOX_COOKIE)
        if not files:
            raise Exception("Extractor ne koi file nahi di.")

        os.makedirs(config.DOWNLOAD_DIR, exist_ok=True)
        sent_any = False
        errors = []

        for f in files:
            fname = safe_name(f.get("name"))
            size = int(f.get("size") or 0)

            if size > config.MAX_SIZE:
                errors.append(f"{fname}: 2GB से बड़ी है, स्किप")
                continue

            path = os.path.join(
                config.DOWNLOAD_DIR, f"{uid}_{int(time.time())}_{fname}"
            )
            await safe_edit(
                status, f"⬇️ डाउनलोड हो रहा है\n📁 {fname}\n📦 {human(size)}"
            )

            try:
                await terabox.download(
                    f["download_url"],
                    cookie=config.TERABOX_COOKIE,
                    path=path,
                    progress=make_progress(status, fname, "⬇️ Downloading"),
                    proxy=config.DOWNLOAD_PROXY,
                )
                if os.path.getsize(path) > config.MAX_SIZE:
                    errors.append(f"{fname}: 2GB से बड़ी है, स्किप")
                    continue
                await safe_edit(status, f"📤 Telegram पर भेज रहा हूँ\n📁 {fname}")
                ftype, fid = await upload(m, path, fname, status)
                if len(files) == 1:
                    await db.set_cache(ck, fid, ftype)
                sent_any = True
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"File fail {fname}: {e}", flush=True)
                detail = f"{fname}: {e}"
                if uid == config.OWNER_ID:
                    detail += f"\n🔗 {str(f.get('download_url', ''))[:300]}"
                errors.append(detail)
            finally:
                if path and os.path.exists(path):
                    os.remove(path)
                path = None

        if sent_any:
            await db.consume(uid)
            await safe_delete(status)
        else:
            await safe_edit(status, "❌ कोई फ़ाइल नहीं भेज पाया।")

        if errors:
            await m.reply(
                "⚠️ " + "\n".join(errors)[:3500],
                parse_mode=ParseMode.DISABLED,
            )

    except asyncio.CancelledError:
        await safe_edit(status, "🛑 रद्द कर दिया गया।")
    except Exception as e:
        print(f"Process error: {e}", flush=True)
        await safe_edit(status, f"❌ Error: {str(e)[:900]}")
        if uid != config.OWNER_ID:
            try:
                await app.send_message(
                    config.OWNER_ID,
                    f"⚠️ User {uid} error:\n{str(e)[:3500]}",
                )
            except Exception:
                pass
    finally:
        if path and os.path.exists(path):
            os.remove(path)
        active_tasks.pop(uid, None)


# ============ health server ============
async def health(request):
    return web.Response(text="Bot is alive ✅")


async def start_web():
    web_app = web.Application()
    web_app.router.add_get("/", health)
    runner = web.AppRunner(web_app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.PORT).start()
    print(f"🌐 Web server on port {config.PORT}", flush=True)


async def main():
    if not config.BOT_TOKEN:
        raise SystemExit("❌ BOT_TOKEN missing")
    if not config.MONGO_URI:
        raise SystemExit("❌ MONGO_URI missing")
    if config.OWNER_ID == 0:
        print("⚠️ OWNER_ID not set — admin commands dead", flush=True)
    if config.UPI_ID == "yourupi@okaxis":
        print("⚠️ UPI_ID is placeholder — payments will fail", flush=True)
    if not config.TERABOX_COOKIE:
        print("⚠️ TERABOX_COOKIE empty — cookie extractor skipped", flush=True)

    await db.init_db()
    await start_web()
    await app.start()
    me = await app.get_me()
    print(f"✅ Bot started as @{me.username}", flush=True)
    print(f"🔁 Download proxy: {'ON' if config.DOWNLOAD_PROXY else 'OFF'}", flush=True)
    await idle()
    await app.stop()


# ============ SAFE SHUTDOWN FIX ============
if __name__ == "__main__":
    import sys
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print(f"Shutdown error: {e}", flush=True)
    finally:
        loop.close()
        sys.exit(0)
