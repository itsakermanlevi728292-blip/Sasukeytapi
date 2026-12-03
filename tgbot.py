"""Telegram key-bot. API service (main.py) ke andar hi chalta hai, alag deploy nahi chahiye."""
import os
import re
import secrets
from datetime import datetime

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

PUBLIC_URL = os.getenv("PUBLIC_URL", "https://sasukeytapi.onrender.com")
ADMIN_IDS = {int(x) for x in os.getenv("TG_ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
H = ParseMode.HTML

# ---------- small caps ----------
_SC = dict(zip("abcdefghijklmnopqrstuvwxyz", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ"))
_SC.update({k.upper(): v for k, v in _SC.items()})
# in cheezon ko bilkul mat chhedo: <code>..</code>, html tags, links, /commands, &entities;
_SKIP = re.compile(r"(<code>.*?</code>|<[^>]+>|https?://\S+|/\w+|&\w+;)", re.S)


def sc(text):
    """Text ko small caps me badalta hai (code/tags/links/commands safe rehte hain)."""
    parts = _SKIP.split(text)
    return "".join(p if i % 2 else p.translate(str.maketrans(_SC)) for i, p in enumerate(parts))


# Apna Telegram username (bina @ ke) env me daalo ya yahin likh do
OWNER_USERNAME = os.getenv("OWNER_USERNAME", "sasuke_qt")
# Image: direct link ya local file path (START_IMAGE env se bhi de sakte ho)
START_IMAGE = os.getenv("START_IMAGE", "https://files.catbox.moe/1gvirw.jpg")

START_CAPTION = f"""✦ ʜᴇʏ ʙᴀʙʏ! ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ ᴀᴘɪ ᴋᴇʏ ʙᴏᴛ ⚡

╭───────────────
│ ✧ ᴘᴏᴡᴇʀꜰᴜʟ ᴀᴘɪ ᴋᴇʏ ᴍᴀɴᴀɢᴇᴍᴇɴᴛ ʙᴏᴛ.
│ ✧ ꜰᴀꜱᴛ & ꜱᴍᴏᴏᴛʜ ᴀᴘɪ ɢᴇɴᴇʀᴀᴛɪᴏɴ.
│ ✧ ꜱᴇᴄᴜʀᴇ ᴀɴᴅ ʀᴇʟɪᴀʙʟᴇ ᴀᴘɪ ᴀᴄᴄᴇꜱꜱ.
│ ✧ ᴇᴀꜱʏ ᴛᴏ ᴜꜱᴇ ᴡɪᴛʜ ꜱɪᴍᴘʟᴇ ᴄᴏᴍᴍᴀɴᴅꜱ.
│ ✧ 24/7 ꜱᴍᴏᴏᴛʜ ʙᴏᴛ ꜱᴇʀᴠɪᴄᴇ.
╰───────────────

❖ ᴄʟɪᴄᴋ ᴛʜᴇ ʙᴜᴛᴛᴏɴꜱ ʙᴇʟᴏᴡ ᴛᴏ ᴇxᴘʟᴏʀᴇ ᴍʏ ꜰᴇᴀᴛᴜʀᴇꜱ ᴀɴᴅ ᴄᴏᴍᴍᴀɴᴅꜱ.

⚡ ᴘᴏᴡᴇʀᴇᴅ ʙʏ : <a href="https://t.me/{OWNER_USERNAME}">ѕαѕυкє</a>

♡ ᴛʜᴀɴᴋꜱ ꜰᴏʀ ᴜꜱɪɴɢ ᴏᴜʀ ʙᴏᴛ!"""

FEATURES_TEXT = sc(
    "✨ <b>Features</b>\n\n"
    "🎧 Audio stream/download API\n"
    "🎬 Video stream/download API\n"
    "📡 Live stream support\n"
    "🔑 Personal API key + daily limit\n"
    "🪙 Coins se extra usage\n"
    "🔄 Daily reset 00:00 IST"
)

COMMANDS_TEXT = sc(
    "📜 <b>Commands</b>\n\n"
    "/getkey - apni API key lo\n"
    "/usage - aaj ka usage\n"
    "/api - endpoints aur example\n"
    "/resetkey - nayi key banao\n"
    "/coins on|off - free limit ke baad coins use karo"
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
        await update.message.reply_text(sc("🔒 Key sirf DM me milti hai. Mujhe private me /getkey bhejo."))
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
    except Exception:  # image fail ho to text bhej do
        await update.message.reply_text(
            START_CAPTION, parse_mode=H, reply_markup=main_buttons(),
            disable_web_page_preview=True,
        )


async def start_buttons(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    action = q.data.split(":", 1)[1]
    if action == "getkey":
        if q.message.chat.type != "private":
            return await q.answer(sc("🔒 Key sirf DM me milti hai. Mujhe private me /getkey bhejo."), show_alert=True)
        await q.answer()
        key, new = get_or_create(q.from_user.id)
        r = row_of(q.from_user.id)
        return await q.message.reply_text(
            sc(("✅ Teri nayi key ban gayi:\n" if new else "🔑 Teri key:\n")
            + f"<code>{key}</code>\n\n" + usage_text(r)
            + "\n\n⚠️ Ye key kisi ko mat dena. Leak ho to /resetkey."),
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
        pass  # same content pe tap ho to ignore


async def getkey(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await private_only(update):
        return
    key, new = get_or_create(update.effective_user.id)
    r = row_of(update.effective_user.id)
    await update.message.reply_text(
        sc(("✅ Teri nayi key ban gayi:\n" if new else "🔑 Teri key:\n")
        + f"<code>{key}</code>\n\n"
        + usage_text(r)
        + "\n\n⚠️ Ye key kisi ko mat dena. Leak ho to /resetkey."),
        parse_mode=H,
    )


async def usage(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    r = row_of(update.effective_user.id)
    await update.message.reply_text(sc("📊 <b>Aaj ka usage</b>\n\n" + usage_text(r)), parse_mode=H)


async def api_info(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        sc("<b>Endpoints</b>\n"
        f"<code>{PUBLIC_URL}/api/audio/{{video_id}}</code>\n"
        f"<code>{PUBLIC_URL}/api/video/{{video_id}}</code>\n"
        f"<code>{PUBLIC_URL}/api/live/{{live_video_id}}</code>\n"
        f"<code>{PUBLIC_URL}/download?url={{video_id}}&amp;type=audio&amp;api_key=KEY</code> (file)\n\n"
        "Key: <code>?key=KEY</code> ya header <code>X-API-Key</code>"),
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
        sc(f"🔄 Nayi key:\n<code>{new}</code>\n\nPurani key ab band hai."), parse_mode=H
    )


async def coins(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    arg = (ctx.args[0].lower() if ctx.args else "")
    if arg not in ("on", "off"):
        return await update.message.reply_text(sc("Use: /coins on  ya  /coins off"))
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
    await update.message.reply_text(sc(f"✅ {amt} coins add kiye (user {uid})."))


async def stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    m = core()
    with m.lock:
        total = m.db.execute("SELECT COUNT(*) c FROM keys").fetchone()["c"]
        a = m.db.execute("SELECT COALESCE(SUM(audio_used),0) s FROM keys").fetchone()["s"]
        v = m.db.execute("SELECT COALESCE(SUM(video_used),0) s FROM keys").fetchone()["s"]
    await update.message.reply_text(sc(f"👥 Users/keys: {total}\n🎧 Audio aaj: {a}\n🎬 Video aaj: {v}"))


# ---------- start / stop ----------
async def start_bot(token):
    app = Application.builder().token(token).build()
    for name, fn in [
        ("start", start), ("help", start), ("getkey", getkey), ("mykey", getkey),
        ("usage", usage), ("api", api_info), ("resetkey", resetkey), ("coins", coins),
        ("addcoins", addcoins), ("stats", stats),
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
  
