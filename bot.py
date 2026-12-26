#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
جني جرايس — بوت تليجرام
========================
غلاف تليجرام حوالين محرك genie_grace (engine.py):
شات + فويس نوت + ملفات + بوابة موافقة حقيقية + ذاكرة بين الجلسات.

المتغيرات المطلوبة:
  TELEGRAM_TOKEN   توكن البوت من BotFather
  GEMINI_API_KEY   مفتاح Google AI Studio المجاني
اختيارية:
  GEMINI_MODEL     الافتراضي gemini-3.5-flash-lite
  ALLOWED_IDS      أرقام تليجرام المسموح لها (فاصلة بينهم). فاضي = أول واحد يراسل البوت يتقفل عليه.
  GENIE_DIR        مكان ملفات البيانات (الافتراضي /tmp/genie_grace)
  PORT             بورت سيرفر الصحة (الافتراضي 7860)
  HF_TOKEN + HF_DATA_REPO   لحفظ المهام والذاكرة في داتاسِت خاص على Hugging Face
"""

import asyncio
import json
import logging
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

os.environ.setdefault("GENIE_DIR", "/tmp/genie_grace")

import engine  # noqa: E402  (لازم بعد ضبط GENIE_DIR)
from google import genai
from google.genai import types
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
for _noisy in ("httpx", "httpx2", "telegram.ext.Application", "telegram.Bot"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)
log = logging.getLogger("genie")

# ملف أخطاء بيتزامن مع HF عشان أقدر أراقب من غير ما أفتح الداشبورد
try:
    from logging.handlers import RotatingFileHandler
    _err = RotatingFileHandler(engine.DATA_DIR / "errors.log", maxBytes=200_000,
                               backupCount=2, encoding="utf-8")
    _err.setLevel(logging.WARNING)
    _err.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(_err)
except Exception:
    pass

TOKEN = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
API_KEY = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
MODEL = (os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip()
ALLOWED = {int(x) for x in re.split(r"[,\s]+", os.environ.get("ALLOWED_IDS", "")) if x.strip().isdigit()}
OWNER_FILE = engine.DATA_DIR / "owner.json"
MEM_FILE = engine.DATA_DIR / "memory.json"

engine.MODEL_NAME = MODEL
client = genai.Client(api_key=API_KEY) if API_KEY else None
CHATS = {}


# ============================ الذاكرة ============================

def _read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_memory():
    return _read_json(MEM_FILE, {"facts": []})


def remember(fact: str) -> dict:
    """بيحفظ معلومة أو تفضيل عن عبدالله في الذاكرة الدائمة عشان تفضل بين الجلسات.

    Args:
        fact: المعلومة في سطر واحد واضح (مثال: بيحب الردود المختصرة، أو اسم شركته جريس ترافيل).

    Returns:
        dict فيه status و message.
    """
    fact = (fact or "").strip()
    if not fact:
        return {"status": "error", "message": "المعلومة فاضية."}
    mem = load_memory()
    facts = mem.get("facts", [])
    if fact in facts:
        return {"status": "ok", "message": "المعلومة دي محفوظة أصلاً."}
    facts.append(fact)
    mem["facts"] = facts[-200:]
    _write_json(MEM_FILE, mem)
    return {"status": "ok", "message": f"حفظت: {fact}", "count": len(mem["facts"])}


def memory_block():
    facts = load_memory().get("facts", [])
    if not facts:
        return ""
    lines = "\n".join(f"- {f}" for f in facts[-60:])
    return ("\n\nذاكرة دائمة عن عبدالله (اتعلمتها من كلامه قبل كده، استخدمها):\n" + lines + "\n")


engine.TOOLS = list(engine.TOOLS) + [remember]


def _system_instruction():
    return engine.SYSTEM_INSTRUCTION + memory_block() + (
        "\n\nإنت شغال جوه بوت تليجرام. المستخدم بيبعتلك رسايل نصية أو فويس نوت. "
        "لو جالك تفريغ فويس مكتوب قبله «🎙️»، ده كلامه هو. "
        "أي ملف بتعمله بيتبعت له أوتوماتيك على تليجرام بعد ردك، فقول اسم الملف بس في سطر."
    )


# ============================ الموافقة والملفات ============================

def snapshot():
    return {str(p) for p in engine.OUT_DIR.rglob("*") if p.is_file()}


def new_files(before):
    now = {str(p) for p in engine.OUT_DIR.rglob("*") if p.is_file()}
    return sorted(now - before)


def get_chat(uid):
    if uid not in CHATS:
        CHATS[uid] = client.chats.create(
            model=MODEL,
            config=types.GenerateContentConfig(
                system_instruction=_system_instruction(),
                tools=engine.TOOLS,
                temperature=0.4,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=False),
            ),
        )
    return CHATS[uid]


def reset_chat(uid):
    CHATS.pop(uid, None)


def ask(uid, text):
    resp = get_chat(uid).send_message(text)
    return (getattr(resp, "text", None) or "").strip()


def transcribe(data: bytes, mime: str) -> str:
    resp = client.models.generate_content(
        model=MODEL,
        contents=[
            types.Part.from_bytes(data=data, mime_type=mime),
            "فرّغ الكلام اللي في التسجيل ده بالعربي المصري زي ما هو، من غير أي تعليق أو إضافات. "
            "لو مفيش كلام مفهوم اكتب: (مفيش كلام واضح).",
        ],
    )
    return (resp.text or "").strip()


# ============================ تليجرام ============================

def is_allowed(uid) -> bool:
    if ALLOWED:
        return uid in ALLOWED
    owner = _read_json(OWNER_FILE, {}).get("owner_id")
    if owner:
        return uid == owner
    _write_json(OWNER_FILE, {"owner_id": uid, "since": time.strftime("%Y-%m-%d %H:%M:%S")})
    log.warning("bootstrapped owner id %s", uid)
    return True


async def reply_long(msg, text):
    text = text or "…"
    for i in range(0, len(text), 3800):
        await msg.reply_text(text[i:i + 3800])


async def run_prompt(update: Update, ctx: ContextTypes.DEFAULT_TYPE, text: str):
    msg = update.effective_message
    uid = update.effective_user.id
    if not is_allowed(uid):
        await msg.reply_text("البوت ده خاص. مش مسموح لك.")
        return
    if client is None:
        await msg.reply_text("⚠️ مفيش مفتاح Gemini متظبط على السيرفر.")
        return

    granted = engine.grant_from_user_text(text)
    if granted:
        await msg.reply_text(f"✅ موافقة اتسجلت: {granted[1]}\nبنفذ دلوقتي.")

    before = snapshot()
    await ctx.bot.send_chat_action(chat_id=msg.chat_id, action=ChatAction.TYPING)
    try:
        answer = await asyncio.to_thread(ask, uid, text)
    except Exception as e:
        log.exception("model call failed")
        reset_chat(uid)
        await reply_long(msg, engine._explain_error(e))
        return

    await reply_long(msg, answer)
    for path in new_files(before):
        try:
            with open(path, "rb") as fh:
                await ctx.bot.send_document(chat_id=msg.chat_id, document=fh, filename=Path(path).name)
        except Exception:
            log.exception("send document failed: %s", path)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = (update.effective_message.text or "").strip()
    if text:
        await run_prompt(update, ctx, text)


async def on_voice(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    uid = update.effective_user.id
    if not is_allowed(uid):
        await msg.reply_text("البوت ده خاص. مش مسموح لك.")
        return
    if client is None:
        await msg.reply_text("⚠️ مفيش مفتاح Gemini متظبط على السيرفر.")
        return
    voice = msg.voice or msg.audio or msg.video_note
    tg_file = await ctx.bot.get_file(voice.file_id)
    raw = bytes(await tg_file.download_as_bytearray())
    mime = getattr(voice, "mime_type", None) or "audio/ogg"
    await ctx.bot.send_chat_action(chat_id=msg.chat_id, action=ChatAction.TYPING)
    try:
        said = await asyncio.to_thread(transcribe, raw, mime)
    except Exception as e:
        log.exception("transcribe failed")
        await reply_long(msg, "مش قادر أسمع التسجيل: " + engine._explain_error(e))
        return
    await msg.reply_text(f"🎙️ سمعتك بتقول: {said}")
    await run_prompt(update, ctx, "🎙️ " + said)


async def on_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    uid = update.effective_user.id
    if not is_allowed(uid):
        await msg.reply_text("البوت ده خاص. مش مسموح لك.")
        return
    if client is None:
        await msg.reply_text("⚠️ مفيش مفتاح Gemini متظبط على السيرفر.")
        return
    photo = msg.photo[-1]
    tg_file = await ctx.bot.get_file(photo.file_id)
    raw = bytes(await tg_file.download_as_bytearray())
    caption = (msg.caption or "شوف الصورة دي وقوللي رأيك فيها ولو فيها حاجة محتاجة تنفيذ نفذها.").strip()
    before = snapshot()
    await ctx.bot.send_chat_action(chat_id=msg.chat_id, action=ChatAction.TYPING)

    def _go():
        chat = get_chat(uid)
        return chat.send_message([types.Part.from_bytes(data=raw, mime_type="image/jpeg"), caption])

    try:
        resp = await asyncio.to_thread(_go)
        answer = (getattr(resp, "text", None) or "").strip()
    except Exception as e:
        log.exception("photo failed")
        reset_chat(uid)
        await reply_long(msg, engine._explain_error(e))
        return
    await reply_long(msg, answer)
    for path in new_files(before):
        with open(path, "rb") as fh:
            await ctx.bot.send_document(chat_id=msg.chat_id, document=fh, filename=Path(path).name)


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if not is_allowed(uid):
        await update.message.reply_text("البوت ده خاص. مش مسموح لك.")
        return
    await update.message.reply_text(
        "أهلاً يا فندم. أنا جني جرايس — مساعدك الشخصي.\n"
        "ابعتلي طلبك بالكتابة أو فويس نوت: Excel، Word، مهام، خطة حملة، سكربت فيديو، أو أي شغل.\n"
        "أي نشر أو صرف أو حملة مدفوعة مش هيتنفذ غير لما تكتب «موافق <الكود>».\n\n"
        "أوامر: /id /tasks /files /reset /help"
    )


async def cmd_id(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"ID: {update.effective_user.id}")


async def cmd_tasks(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await reply_long(update.message, engine.list_tasks().get("message", ""))


async def cmd_files(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await reply_long(update.message, engine.list_outputs().get("message", ""))


async def cmd_reset(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    reset_chat(update.effective_user.id)
    await update.message.reply_text("ابتدينا جلسة جديدة. الملفات والمهام والذاكرة زي ما هي.")


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "/start تشغيل\n/id رقمك\n/tasks المهام\n/files الملفات\n/reset جلسة جديدة\n"
        "أي رسالة تانية = طلب. فويس نوت مدعوم."
    )


# ============================ سيرفر الصحة والحفظ ============================

def start_health_server():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"genie grace is awake")

        def log_message(self, *a):
            pass

    port = int(os.environ.get("PORT", "7860"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log.info("health server on %s", port)


def keepalive_loop():
    host = os.environ.get("SPACE_HOST")
    base = os.environ.get("RENDER_EXTERNAL_URL") or (f"https://{host}" if host else "")
    if not base:
        return
    base = base.rstrip("/") + "/"
    while True:
        try:
            urllib.request.urlopen(base, timeout=30).read()
        except Exception:
            pass
        time.sleep(600)


def _files_state():
    out = {}
    for p in engine.DATA_DIR.rglob("*"):
        if p.is_file():
            try:
                out[str(p)] = p.stat().st_mtime
            except OSError:
                pass
    return out


def hf_sync_loop():
    token = os.environ.get("HF_TOKEN")
    repo = os.environ.get("HF_DATA_REPO")
    if not token or not repo:
        return
    try:
        from huggingface_hub import HfApi, snapshot_download
    except Exception:
        log.warning("huggingface_hub missing; no persistence")
        return
    api = HfApi(token=token)
    try:
        snapshot_download(repo_id=repo, repo_type="dataset", local_dir=str(engine.DATA_DIR),
                          token=token, allow_patterns=["*.json", "*.jsonl"])
        log.info("data restored from %s", repo)
    except Exception as e:
        log.info("nothing restored (%s)", e)
    last = _files_state()
    while True:
        time.sleep(120)
        now = _files_state()
        if now != last:
            try:
                api.upload_folder(repo_id=repo, repo_type="dataset", folder_path=str(engine.DATA_DIR),
                                  token=token, commit_message="sync")
                last = now
                log.info("data synced to %s", repo)
            except Exception as e:
                log.warning("sync failed: %s", e)


def main():
    if not TOKEN:
        raise SystemExit("TELEGRAM_TOKEN مش متظبط")
    if not API_KEY:
        log.warning("GEMINI_API_KEY مش متظبط — البوت هيرد بخطأ")
    start_health_server()
    threading.Thread(target=keepalive_loop, daemon=True).start()
    threading.Thread(target=hf_sync_loop, daemon=True).start()

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(CommandHandler("tasks", cmd_tasks))
    app.add_handler(CommandHandler("files", cmd_files))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO | filters.VIDEO_NOTE, on_voice))
    app.add_handler(MessageHandler(filters.PHOTO, on_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    log.info("جني جرايس شغال على موديل %s", MODEL)
    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
