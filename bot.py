import os
import re
import time
import asyncio

from aiohttp import web
from pyrogram import Client, filters, idle
from pyrogram.enums import ChatMemberStatus
from pyrogram.types import (
    InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup,
)

import config
import database as db
import terabox

# in_memory=True: Render ki disk ephemeral hai, session file nahi banegi
app = Client(
    "terabox_bot",
    api_id=config.API_ID,
    api_hash=config.API_HASH,
    bot_token=config.BOT_TOKEN,
    in_memory=True,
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

# Jinhone "Buy Premium" dabaya hai, sirf unke screenshot owner ko jayenge
waiting_payment = set()
active_tasks = {}   # user_id -> asyncio.Task


def human(n):
    n = float(n)
    for u in ["B", "KB", "MB", "GB"]:
        if n < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def safe_name(name):
    name = re.sub(r"[\\/:*?\"<>|]", "_", name)
    return name[:150] or "file"


def fmt_date(ts):
    return time.strftime("%d %b %Y", time.localtime(ts))


# ============ Force Subscribe ============
async def not_joined(user_id):
    pending = []
    for ch in config.FSUB_CHANNELS:
        try:
            m = await app.get_chat_member(ch, user_id)
            if m.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED):
                pending.append(ch)
        except Exception:
            pending.append(ch)
    return pending


async def channel_link(ch):
    try:
        chat = await app.get_chat(ch)
        if chat.username:
            return f"https://t.me/{chat.username}"
        if chat.invite_link:
            return chat.invite_link
        return await app.export_chat_invite_link(ch)
    except Exception:
        return "https://t.me/"


async def fsub_guard(message):
    """True = allowed. False = join message bhej diya."""
    pending = await not_joined(message.from_user.id)
    if not pending:
        return True
    buttons = []
    for ch in pending:
        buttons.append([InlineKeyboardButton("📢 Join Channel", url=await channel_link(ch))])
    buttons.append([InlineKeyboardButton("✅ Joined", callback_data="check_fsub")])
    await message.reply(
        "आपको इस बॉट का उपयोग करने से पहले नीचे दिए गए चैनल्स को जॉइन करना होगा 👇",
        reply_markup=InlineKeyboardMarkup(buttons),
    )
    return False


# ============ User commands ============
@app.on_message(filters.command("start") & filters.private)
async def start_cmd(_, m):
    await db.add_user(m.from_user.id)
    await m.reply(
        f"👋 नमस्ते {m.from_user.first_name}!\n\n"
        "मैं **TeraBox Video & Photo Downloader** बॉट हूँ।\n"
        "कोई भी TeraBox लिंक भेजें, मैं फ़ाइल यहीं भेज दूँगा।\n"
        "HD क्वालिटी, 2GB तक। 🚀",
        reply_markup=MENU,
    )


@app.on_message(filters.command("help") & filters.private)
async def help_cmd(_, m):
    await m.reply(
        "📖 **कैसे इस्तेमाल करें**\n"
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
        "🔒 **Privacy Policy**\n\n"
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
        "🧑‍💻 **My Plan**\n\n"
        f"🆔 Your ID: `{user_id}`\n"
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


# ============ Menu buttons ============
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


# ============ Callbacks ============
@app.on_callback_query(filters.regex("^check_fsub$"))
async def cb_fsub(_, q):
    if await not_joined(q.from_user.id):
        await q.answer("अभी भी सारे चैनल जॉइन नहीं हुए ❌", show_alert=True)
    else:
        await q.answer("धन्यवाद! अब लिंक भेजें ✅", show_alert=True)
        try:
            await q.message.delete()
        except Exception:
            pass


@app.on_callback_query(filters.regex("^plans$"))
async def cb_plans(_, q):
    await q.message.reply(
        "✨ **Premium Plans**\n\n"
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
        "💳 **Payment कैसे करें**\n\n"
        f"UPI ID: `{config.UPI_ID}`\n\n"
        f"• 1 महीना - ₹{config.PRICE_1M}\n"
        f"• 3 महीने - ₹{config.PRICE_3M}\n"
        f"• 1 साल - ₹{config.PRICE_1Y}\n\n"
        "1️⃣ ऊपर दिए UPI पर पैसे भेजें\n"
        "2️⃣ Payment का **screenshot इसी चैट में भेजें**\n"
        "3️⃣ Verify होते ही आपका Premium चालू हो जाएगा ✅"
    )
    await q.answer()


# ============ Payment screenshot -> Owner ============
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
                "💰 **Payment Proof**\n\n"
                f"👤 User: {m.from_user.mention}\n"
                f"🆔 ID: `{uid}`\n"
                f"📛 Username: @{m.from_user.username or 'none'}"
            ),
            reply_markup=kb,
        )
    except Exception as e:
        print(f"Owner ko proof nahi gaya: {e}")


@app.on_callback_query(filters.regex(r"^ap_(\d+)_(\d+)$"))
async def cb_approve(_, q):
    if q.from_user.id != config.OWNER_ID:
        return await q.answer("सिर्फ owner के लिए।", show_alert=True)

    uid = int(q.matches[0].group(1))
    days = int(q.matches[0].group(2))
    until = await db.set_premium(uid, days)

    try:
        await app.send_message(
            uid,
            "🎉 **Premium Activated!**\n\n"
            f"⏳ Validity: {days} दिन\n"
            f"📅 Valid till: {fmt_date(until)}\n"
            "♾ अब unlimited downloads कर सकते हैं। धन्यवाद ❤️"
        )
    except Exception:
        pass

    try:
        await q.edit_message_caption(
            (q.message.caption or "") + f"\n\n✅ APPROVED: {days} days (till {fmt_date(until)})"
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
        await q.edit_message_caption((q.message.caption or "") + "\n\n❌ REJECTED")
    except Exception:
        pass
    await q.answer("Reject kar diya")


# ============ Admin commands ============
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
        return await m.reply("Usage: /addpremium <user_id> <days>\nExample: /addpremium 123456789 30")

    await db.add_user(uid)
    until = await db.set_premium(uid, days)
    await m.reply(f"✅ `{uid}` को {days} दिन का premium मिला (till {fmt_date(until)}).")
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
    await m.reply(f"✅ `{uid}` का premium हटा दिया।")


@app.on_message(filters.command("premiumlist") & filters.user(config.OWNER_ID))
async def premlist_cmd(_, m):
    rows = await db.premium_users()
    if not rows:
        return await m.reply("कोई premium user नहीं है।")
    txt = f"💎 **Premium Users ({len(rows)})**\n\n"
    for uid, until in rows:
        txt += f"• `{uid}` till {fmt_date(until)}\n"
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
    await status.edit(f"✅ Sent: {ok}\n❌ Failed: {fail}")


# ============ Main link handler ============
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


async def process(m, link):
    uid = m.from_user.id
    status = await m.reply("🔎 लिंक चेक कर रहा हूँ...")
    path = None

    try:
        # Cache: same link pehle aaya ho to turant bhejo
        cached = await db.get_cache(link)
        if cached:
            try:
                if cached["file_type"] == "video":
                    await m.reply_video(cached["file_id"], caption="⚡ Fast delivery")
                elif cached["file_type"] == "photo":
                    await m.reply_photo(cached["file_id"], caption="⚡ Fast delivery")
                else:
                    await m.reply_document(cached["file_id"], caption="⚡ Fast delivery")
                await db.consume(uid)
                await status.delete()
                return
            except Exception:
                pass  # cache kharab, fresh download

        files = await terabox.get_files(link, config.TERABOX_COOKIE)
        os.makedirs(config.DOWNLOAD_DIR, exist_ok=True)
        sent_any = False

        for f in files:
            if f["size"] > config.MAX_SIZE:
                await m.reply(f"⚠️ {f['name']} 2GB से बड़ी है, स्किप की गई।")
                continue

            fname = safe_name(f["name"])
            path = os.path.join(config.DOWNLOAD_DIR, f"{uid}_{fname}")
            await status.edit(f"⬇️ डाउनलोड हो रहा है\n📁 {fname}\n📦 {human(f['size'])}")

            last = [0.0]

            async def prog(done, total, label="⬇️ Downloading"):
                now = time.time()
                if now - last[0] >= 5:
                    last[0] = now
                    pct = done * 100 // total if total else 0
                    try:
                        await status.edit(
                            f"{label}\n📁 {fname}\n{pct}% • {human(done)} / {human(total)}"
                        )
                    except Exception:
                        pass

            async def up_prog(done, total):
                await prog(done, total, "📤 Uploading")

            await terabox.download(f["download_url"], config.TERABOX_COOKIE, path, prog)

            low = fname.lower()
            if low.endswith((".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v")):
                sent = await m.reply_video(
                    path, caption=f"✅ {fname}", supports_streaming=True, progress=up_prog
                )
                ftype, fid = "video", sent.video.file_id
            elif low.endswith((".jpg", ".jpeg", ".png", ".webp")):
                sent = await m.reply_photo(path, caption=f"✅ {fname}", progress=up_prog)
                ftype, fid = "photo", sent.photo.file_id
            else:
                sent = await m.reply_document(path, caption=f"✅ {fname}", progress=up_prog)
                ftype, fid = "doc", sent.document.file_id

            if len(files) == 1:
                await db.set_cache(link, fid, ftype)
            sent_any = True

            if os.path.exists(path):
                os.remove(path)
            path = None

        # Ek link = ek download count
        if sent_any:
            await db.consume(uid)
        await status.delete()

    except asyncio.CancelledError:
        try:
            await status.edit("🛑 रद्द कर दिया गया।")
        except Exception:
            pass
    except Exception as e:
        try:
            await status.edit(f"❌ Error: {e}")
        except Exception:
            pass
    finally:
        if path and os.path.exists(path):
            os.remove(path)
        active_tasks.pop(uid, None)


# ============ Web server (Render port + keep-alive) ============
async def health(request):
    return web.Response(text="Bot is alive ✅")


async def start_web():
    web_app = web.Application()
    web_app.router.add_get("/", health)
    runner = web.AppRunner(web_app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.PORT).start()
    print(f"🌐 Web server on port {config.PORT}")


async def main():
    await db.init_db()
    await start_web()
    await app.start()
    me = await app.get_me()
    print(f"✅ Bot started as @{me.username}")
    await idle()
    await app.stop()


if __name__ == "__main__":
    loop = asyncio.get_event_loop()
    loop.run_until_complete(main())
