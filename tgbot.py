"""Telegram key-bot. API service (main.py) ke andar hi chalta hai, alag deploy nahi chahiye."""
import os
import secrets
from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

PUBLIC_URL = os.getenv("PUBLIC_URL", "https://sasukeytapi.onrender.com")
ADMIN_IDS = {int(x) for x in os.getenv("TG_ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
H = ParseMode.HTML


def core():
    import main  # main.py already loaded hai, wahi module milta hai
    return main


# ---------- DB helpers ----------
def get_or_create(user_id):
    m = core()
    owner = f"tg:{user_id}"
    with m.lock:
        row = m.db.execute("SELECT key FROM keys WHERE owner=?", (owner,)).fetchone()
        if row:
            return row["key"], False
        k = m.KEY_PREFIX + secrets.token_hex(16)
        m.db.execute(
            "INSERT INTO keys (key, owner, audio_limit, video_limit, reset_date, created_at) VALUES (?,?,?,?,?,?)",
            (k, owner, m.AUDIO_LIMIT, m.VIDEO_LIMIT, m.today_ist(), datetime.now(m.IST).isoformat()),
        )
        m.db.commit()
        return k, True


def row_of(user_id):
    m = core()
    key, _ = get_or_create(user_id)
    with m.lock:
        return m.get_row(key)


def usage_text(r):
    return (
        f"🎧 Audio: <b>{r['audio_used']}/{r['audio_limit']}</b>\n"
        f"🎬 Video: <b>{r['video_used']}/{r['video_limit']}</b>\n"
        f"🪙 Coins: <b>{round(r['coins'], 4)}</b> "
        f"({'ON' if r['use_coins'] else 'OFF'})\n"
        f"🔄 Reset: 00:00 IST"
    )


async def private_only(update: Update):
    if update.effective_chat.type != "private":
        await update.effective_message.reply_text("🔒 Key sirf DM me milti hai. Mujhe private me /getkey bhejo.")
        return False
    return True


# ---------- user commands ----------
def owner_link():
    u = os.getenv("OWNER_USERNAME", "").lstrip("@")
    if u:
        return f"https://t.me/{u}"
    if ADMIN_IDS:
        return f"tg://user?id={sorted(ADMIN_IDS)[0]}"
    return None


WELCOME = (
    "✦ ʜᴇʏ ʙᴀʙʏ! ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ ᴀᴘɪ ᴋᴇʏ ʙᴏᴛ ⚡\n\n"
    "╭───────────────\n"
    "│ ✧ ᴘᴏᴡᴇʀꜰᴜʟ ᴀᴘɪ ᴋᴇʏ ᴍᴀɴᴀɢᴇᴍᴇɴᴛ ʙᴏᴛ.\n"
    "│ ✧ ꜰᴀꜱᴛ &amp; ꜱᴍᴏᴏᴛʜ ᴀᴘɪ ɢᴇɴᴇʀᴀᴛɪᴏɴ.\n"
    "│ ✧ ꜱᴇᴄᴜʀᴇ ᴀɴᴅ ʀᴇʟɪᴀʙʟᴇ ᴀᴘɪ ᴀᴄᴄᴇꜱꜱ.\n"
    "│ ✧ ᴇᴀꜱʏ ᴛᴏ ᴜꜱᴇ ᴡɪᴛʜ ꜱɪᴍᴘʟᴇ ᴄᴏᴍᴍᴀɴᴅꜱ.\n"
    "│ ✧ 24/7 ꜱᴍᴏᴏᴛʜ ʙᴏᴛ ꜱᴇʀᴠɪᴄᴇ.\n"
    "╰───────────────\n\n"
    "❖ ᴄʟɪᴄᴋ ᴛʜᴇ ʙᴜᴛᴛᴏɴꜱ ʙᴇʟᴏᴡ ᴛᴏ ᴇxᴘʟᴏʀᴇ ᴍʏ ꜰᴇᴀᴛᴜʀᴇꜱ ᴀɴᴅ ᴄᴏᴍᴍᴀɴᴅꜱ.\n\n"
    "⚡ ᴘᴏᴡᴇʀᴇᴅ ʙʏ : {owner}\n\n"
    "♡ ᴛʜᴀɴᴋꜱ ꜰᴏʀ ᴜꜱɪɴɢ ᴏᴜʀ ʙᴏᴛ!"
)


async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    link = owner_link()
    owner = f'<a href="{link}">ѕαѕυкє</a>' if link else "ѕαѕυкє"
    rows = [
        [InlineKeyboardButton("🔑 Get Key", callback_data="k_get"),
         InlineKeyboardButton("📊 Usage", callback_data="k_usage")],
        [InlineKeyboardButton("📡 API Info", callback_data="k_api")],
    ]
    if link:
        rows.append([InlineKeyboardButton("👤 Owner", url=link)])
    await update.effective_message.reply_text(
        WELCOME.format(owner=owner),
        parse_mode=H,
        reply_markup=InlineKeyboardMarkup(rows),
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    fn = {"k_get": getkey, "k_usage": usage, "k_api": api_info}.get(q.data)
    if fn:
        await fn(update, ctx)


async def getkey(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await private_only(update):
        return
    key, new = get_or_create(update.effective_user.id)
    r = row_of(update.effective_user.id)
    await update.effective_message.reply_text(
        ("✅ Teri nayi key ban gayi:\n" if new else "🔑 Teri key:\n")
        + f"<code>{key}</code>\n\n"
        + usage_text(r)
        + "\n\n⚠️ Ye key kisi ko mat dena. Leak ho to /resetkey.",
        parse_mode=H,
    )


async def usage(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    r = row_of(update.effective_user.id)
    await update.effective_message.reply_text("📊 <b>Aaj ka usage</b>\n\n" + usage_text(r), parse_mode=H)


async def api_info(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "<b>Endpoints</b>\n"
        f"<code>{PUBLIC_URL}/api/audio/{{video_id}}</code>\n"
        f"<code>{PUBLIC_URL}/api/video/{{video_id}}</code>\n"
        f"<code>{PUBLIC_URL}/api/live/{{live_video_id}}</code>\n"
        f"<code>{PUBLIC_URL}/download?url={{video_id}}&amp;type=audio&amp;api_key=KEY</code> (file)\n\n"
        "Key: <code>?key=KEY</code> ya header <code>X-API-Key</code>",
        parse_mode=H,
    )


async def resetkey(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await private_only(update):
        return
    m = core()
    uid = update.effective_user.id
    get_or_create(uid)
    new = m.KEY_PREFIX + secrets.token_hex(16)
    with m.lock:
        m.db.execute("UPDATE keys SET key=? WHERE owner=?", (new, f"tg:{uid}"))
        m.db.commit()
    await update.effective_message.reply_text(
        f"🔄 Nayi key:\n<code>{new}</code>\n\nPurani key ab band hai.", parse_mode=H
    )


async def coins(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    arg = (ctx.args[0].lower() if ctx.args else "")
    if arg not in ("on", "off"):
        return await update.effective_message.reply_text("Use: /coins on  ya  /coins off")
    m = core()
    get_or_create(update.effective_user.id)
    with m.lock:
        m.db.execute("UPDATE keys SET use_coins=? WHERE owner=?", (1 if arg == "on" else 0, f"tg:{update.effective_user.id}"))
        m.db.commit()
    await update.effective_message.reply_text(f"🪙 Coins overflow: <b>{arg.upper()}</b>", parse_mode=H)


# ---------- admin commands ----------
def is_admin(update: Update):
    return update.effective_user.id in ADMIN_IDS


async def addcoins(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    try:
        uid, amt = int(ctx.args[0]), float(ctx.args[1])
    except Exception:
        return await update.effective_message.reply_text("Use: /addcoins <user_id> <amount>")
    m = core()
    get_or_create(uid)
    with m.lock:
        m.db.execute("UPDATE keys SET coins=coins+? WHERE owner=?", (amt, f"tg:{uid}"))
        m.db.commit()
    await update.effective_message.reply_text(f"✅ {amt} coins add kiye (user {uid}).")


async def stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    m = core()
    with m.lock:
        total = m.db.execute("SELECT COUNT(*) c FROM keys").fetchone()["c"]
        a = m.db.execute("SELECT COALESCE(SUM(audio_used),0) s FROM keys").fetchone()["s"]
        v = m.db.execute("SELECT COALESCE(SUM(video_used),0) s FROM keys").fetchone()["s"]
    await update.effective_message.reply_text(f"👥 Users/keys: {total}\n🎧 Audio aaj: {a}\n🎬 Video aaj: {v}")


# ---------- start / stop ----------
async def start_bot(token):
    app = Application.builder().token(token).build()
    for name, fn in [
        ("start", start), ("help", start), ("getkey", getkey), ("mykey", getkey),
        ("usage", usage), ("api", api_info), ("resetkey", resetkey), ("coins", coins),
        ("addcoins", addcoins), ("stats", stats),
    ]:
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(on_button, pattern="^k_"))
    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)
    return app


async def stop_bot(app):
    await app.updater.stop()
    await app.stop()
    await app.shutdown()
