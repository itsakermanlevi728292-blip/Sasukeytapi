"""Telegram key bot. Runs inside the API service (main.py), no separate deploy needed."""
import os
import re
import secrets
from datetime import datetime

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

PUBLIC_URL = os.getenv("PUBLIC_URL", "https://web-production-76b9c33e.up.railway.app")
ADMIN_IDS = {int(x) for x in os.getenv("TG_ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
H = ParseMode.HTML

# ---------- small caps ----------
_SC = dict(zip("abcdefghijklmnopqrstuvwxyz", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ"))
_SC.update({k.upper(): v for k, v in _SC.items()})
# never touch these: <code>..</code>, html tags, links, /commands, &entities;
_SKIP = re.compile(r"(<code>.*?</code>|<[^>]+>|https?://\S+|/\w+|&\w+;)", re.S)


def sc(text):
    """Converts text to small caps (code/tags/links/commands stay untouched)."""
    parts = _SKIP.split(text)
    return "".join(p if i % 2 else p.translate(str.maketrans(_SC)) for i, p in enumerate(parts))


# Your Telegram username (without @), set via env or write it here
OWNER_USERNAME = os.getenv("OWNER_USERNAME", "sasuke_qt")
# Image: direct link or local file path (can also be set via START_IMAGE env)
START_IMAGE = os.getenv("START_IMAGE", "https://files.catbox.moe/1gvirw.jpg")

START_CAPTION = f"""<blockquote>✦ ʜᴇʏ ʙᴀʙʏ! ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ ᴀᴘɪ ᴋᴇʏ ʙᴏᴛ ⚡

╭───────────────
│ ✧ ᴘᴏᴡᴇʀꜰᴜʟ ᴀᴘɪ ᴋᴇʏ ᴍᴀɴᴀɢᴇᴍᴇɴᴛ ʙᴏᴛ.
│ ✧ ꜰᴀꜱᴛ &amp; ꜱᴍᴏᴏᴛʜ ᴀᴘɪ ɢᴇɴᴇʀᴀᴛɪᴏɴ.
│ ✧ ꜱᴇᴄᴜʀᴇ ᴀɴᴅ ʀᴇʟɪᴀʙʟᴇ ᴀᴘɪ ᴀᴄᴄᴇꜱꜱ.
│ ✧ ᴇᴀꜱʏ ᴛᴏ ᴜꜱᴇ ᴡɪᴛʜ ꜱɪᴍᴘʟᴇ ᴄᴏᴍᴍᴀɴᴅꜱ.
│ ✧ 24/7 ꜱᴍᴏᴏᴛʜ ʙᴏᴛ ꜱᴇʀᴠɪᴄᴇ.
╰───────────────

❖ ᴄʟɪᴄᴋ ᴛʜᴇ ʙᴜᴛᴛᴏɴꜱ ʙᴇʟᴏᴡ ᴛᴏ ᴇxᴘʟᴏʀᴇ ᴍʏ ꜰᴇᴀᴛᴜʀᴇꜱ ᴀɴᴅ ᴄᴏᴍᴍᴀɴᴅꜱ.

ᴀᴘɪ ᴜʀʟ = <code>{PUBLIC_URL}</code>

⚡ ᴘᴏᴡᴇʀᴇᴅ ʙʏ : <a href="https://t.me/{OWNER_USERNAME}">ѕαѕυкє</a>

♡ ᴛʜᴀɴᴋꜱ ꜰᴏʀ ᴜꜱɪɴɢ ᴏᴜʀ ʙᴏᴛ!</blockquote>"""

FEATURES_TEXT = sc(
    "✨ <b>Features</b>\n\n"
    "🎧 Audio stream/download API\n"
    "🎬 Video stream/download API\n"
    "📡 Live stream support\n"
    "🔑 Personal API key + daily limit\n"
    "🪙 Extra usage with coins\n"
    "🔄 Daily reset at 00:00 IST"
)

COMMANDS_TEXT = sc(
    "📜 <b>Commands</b>\n\n"
    "/getkey - get your API key\n"
    "/usage - today's usage\n"
    "/api - endpoints and examples\n"
    "/resetkey - generate a new key\n"
    "/coins on|off - use coins after the free limit"
)


def main_buttons():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(sc("✨ Features"), callback_data="st:features"),
         InlineKeyboardButton(sc("📜 Commands"), callback_data="st:commands")],
        [InlineKeyboardButton(sc("🔑 Get Key"), callback_data="st:getkey")],
    ])


def back_buttons():
    return InlineKeyboardMarkup([[InlineKeyboardButton(sc("⬅️ Back"), callback_data="st:home")]])


def core():
    import main  # main.py is already loaded, same module is returned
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
        await update.message.reply_text(sc("🔒 Your key is only available in DM. Send /getkey to me in private."))
        return False
    return True


# ---------- user commands ----------
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    try:
        if START_IMAGE.startswith("http"):
            await update.message.reply_photo(
                photo=START_IMAGE, caption=START_CAPTION,
                parse_mode=H, reply_markup=main_buttons(),
            )
        elif os.path.exists(START_IMAGE):
            with open(START_IMAGE, "rb") as img:
                await update.message.reply_photo(
                    photo=img, caption=START_CAPTION,
                    parse_mode=H, reply_markup=main_buttons(),
                )
        else:
            raise FileNotFoundError(START_IMAGE)
    except Exception:  # if image fails, send text only
        await update.message.reply_text(
            START_CAPTION, parse_mode=H, reply_markup=main_buttons(),
            disable_web_page_preview=True,
        )


async def start_buttons(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    action = q.data.split(":", 1)[1]
    if action == "getkey":
        if q.message.chat.type != "private":
            return await q.answer(sc("🔒 Your key is only available in DM. Send /getkey to me in private."), show_alert=True)
        await q.answer()
        key, new = get_or_create(q.from_user.id)
        r = row_of(q.from_user.id)
        if r["banned"]:
            return await q.message.reply_text(sc("🚫 Your key has been banned. Contact the owner."))
        return await q.message.reply_text(
            sc(("✅ Your new key has been created:\n" if new else "🔑 Your key:\n")
            + f"<code>{key}</code>\n\n" + usage_text(r)
            + "\n\n⚠️ Do not share this key with anyone. If it leaks, use /resetkey."),
            parse_mode=H,
        )
    await q.answer()
    text, kb = {
        "features": (FEATURES_TEXT, back_buttons()),
        "commands": (COMMANDS_TEXT, back_buttons()),
        "home": (START_CAPTION, main_buttons()),
    }[action]
    try:
        if q.message.photo:
            await q.edit_message_caption(caption=text, parse_mode=H, reply_markup=kb)
        else:
            await q.edit_message_text(text, parse_mode=H, reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        pass  # ignore if the same content is tapped again


async def getkey(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await private_only(update):
        return
    key, new = get_or_create(update.effective_user.id)
    r = row_of(update.effective_user.id)
    if r["banned"]:
        return await update.message.reply_text(sc("🚫 Your key has been banned. Contact the owner."))
    await update.message.reply_text(
        sc(("✅ Your new key has been created:\n" if new else "🔑 Your key:\n")
        + f"<code>{key}</code>\n\n"
        + usage_text(r)
        + "\n\n⚠️ Do not share this key with anyone. If it leaks, use /resetkey."),
        parse_mode=H,
    )


async def usage(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    r = row_of(update.effective_user.id)
    await update.message.reply_text(sc("📊 <b>Today's usage</b>\n\n" + usage_text(r)), parse_mode=H)


async def api_info(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        sc("<b>Endpoints</b>\n"
        f"<code>{PUBLIC_URL}/api/audio/{{video_id}}</code>\n"
        f"<code>{PUBLIC_URL}/api/video/{{video_id}}</code>\n"
        f"<code>{PUBLIC_URL}/api/live/{{live_video_id}}</code>\n"
        f"<code>{PUBLIC_URL}/download?url={{video_id}}&amp;type=audio&amp;api_key=KEY</code> (file)\n\n"
        "Key: <code>?key=KEY</code> or header <code>X-API-Key</code>"),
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
    await update.message.reply_text(
        sc(f"🔄 New key:\n<code>{new}</code>\n\nYour old key no longer works."), parse_mode=H
    )


async def coins(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    arg = (ctx.args[0].lower() if ctx.args else "")
    if arg not in ("on", "off"):
        return await update.message.reply_text(sc("Use: /coins on or /coins off"))
    m = core()
    get_or_create(update.effective_user.id)
    with m.lock:
        m.db.execute("UPDATE keys SET use_coins=? WHERE owner=?", (1 if arg == "on" else 0, f"tg:{update.effective_user.id}"))
        m.db.commit()
    await update.message.reply_text(sc(f"🪙 Coins overflow: <b>{arg.upper()}</b>"), parse_mode=H)


# ---------- admin commands ----------
def is_admin(update: Update):
    return update.effective_user.id in ADMIN_IDS


async def addcoins(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    try:
        uid, amt = int(ctx.args[0]), float(ctx.args[1])
    except Exception:
        return await update.message.reply_text(sc("Use: /addcoins <user_id> <amount>"))
    m = core()
    get_or_create(uid)
    with m.lock:
        m.db.execute("UPDATE keys SET coins=coins+? WHERE owner=?", (amt, f"tg:{uid}"))
        m.db.commit()
    await update.message.reply_text(sc(f"✅ {amt} coins added (user {uid})."))


async def stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    m = core()
    with m.lock:
        total = m.db.execute("SELECT COUNT(*) c FROM keys").fetchone()["c"]
        a = m.db.execute("SELECT COALESCE(SUM(audio_used),0) s FROM keys").fetchone()["s"]
        v = m.db.execute("SELECT COALESCE(SUM(video_used),0) s FROM keys").fetchone()["s"]
    await update.message.reply_text(sc(f"👥 Users/keys: {total}\n🎧 Audio today: {a}\n🎬 Video today: {v}"))


def _uid_arg(ctx):
    try:
        return int(ctx.args[0])
    except Exception:
        return None


async def ban(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    uid = _uid_arg(ctx)
    if uid is None:
        return await update.message.reply_text(sc("Use: /ban <user_id>"))
    m = core()
    get_or_create(uid)
    with m.lock:
        m.db.execute("UPDATE keys SET banned=1 WHERE owner=?", (f"tg:{uid}",))
        m.db.commit()
    await update.message.reply_text(sc(f"🚫 User {uid} banned. Key no longer works."))


async def unban(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    uid = _uid_arg(ctx)
    if uid is None:
        return await update.message.reply_text(sc("Use: /unban <user_id>"))
    m = core()
    with m.lock:
        m.db.execute("UPDATE keys SET banned=0 WHERE owner=?", (f"tg:{uid}",))
        m.db.commit()
    await update.message.reply_text(sc(f"✅ User {uid} unbanned."))


async def setlimit(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    try:
        uid, a, v = int(ctx.args[0]), int(ctx.args[1]), int(ctx.args[2])
    except Exception:
        return await update.message.reply_text(sc("Use: /setlimit <user_id> <audio_limit> <video_limit>"))
    m = core()
    get_or_create(uid)
    with m.lock:
        m.db.execute("UPDATE keys SET audio_limit=?, video_limit=? WHERE owner=?", (a, v, f"tg:{uid}"))
        m.db.commit()
    await update.message.reply_text(sc(f"✅ User {uid} limit set: audio {a}, video {v}."))


async def userinfo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    uid = _uid_arg(ctx)
    if uid is None:
        return await update.message.reply_text(sc("Use: /userinfo <user_id>"))
    m = core()
    with m.lock:
        row = m.db.execute("SELECT key FROM keys WHERE owner=?", (f"tg:{uid}",)).fetchone()
        if not row:
            return await update.message.reply_text(sc("No key found for this user."))
        r = m.get_row(row["key"])
    status = "🚫 BANNED" if r["banned"] else "✅ Active"
    await update.message.reply_text(
        sc(f"👤 <b>User {uid}</b>\nStatus: {status}\n\n" + usage_text(r)),
        parse_mode=H,
    )


# ---------- start / stop ----------
async def start_bot(token):
    app = Application.builder().token(token).build()
    for name, fn in [
        ("start", start), ("help", start), ("getkey", getkey), ("mykey", getkey),
        ("usage", usage), ("api", api_info), ("resetkey", resetkey), ("coins", coins),
        ("addcoins", addcoins), ("stats", stats),
        ("ban", ban), ("unban", unban), ("setlimit", setlimit), ("userinfo", userinfo),
    ]:
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(start_buttons, pattern=r"^st:"))
    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)
    return app


async def stop_bot(app):
    await app.updater.stop()
    await app.stop()
    await app.shutdown()
  
