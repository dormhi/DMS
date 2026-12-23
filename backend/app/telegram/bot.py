import os
import asyncio
import logging
import time
from typing import Dict, List
from aiogram import Bot, Dispatcher, types, F, BaseMiddleware
from aiogram.filters import CommandStart, Command
from aiogram.types import CallbackQuery, Message
from app.db.session import SessionLocal, init_db
from app.db.models.job import Job, JobState
from app.worker.tasks import process_media_job
from app.telegram.links import (
    DOWNLOAD_OPTIONS,
    MAX_LINKS_PER_MESSAGE,
    build_prompt,
    extract_urls,
    main_keyboard,
    quality_keyboard,
    url_from_prompt,
)
from app.telegram.status import safe_error_summary

init_db()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "YOUR_TELEGRAM_BOT_TOKEN_HERE")
ALLOWED_IDS_RAW = os.getenv("TELEGRAM_ALLOWED_USER_IDS", "")
ALLOWED_USER_IDS: List[int] = []
if ALLOWED_IDS_RAW.strip():
    ALLOWED_USER_IDS = [int(uid.strip()) for uid in ALLOWED_IDS_RAW.split(",") if uid.strip().isdigit()]

DOWNLOAD_DIR = os.getenv("DOWNLOAD_DIR", "/data/downloads")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

RATE_LIMIT_WINDOW = 60
RATE_LIMIT_MAX = 3
_rate_limit_store: Dict[int, List[float]] = {}

dp = Dispatcher()
bot = Bot(token=BOT_TOKEN)


class PrivateModeMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: Message, data: dict):
        if not event.from_user:
            return await handler(event, data)
        if event.from_user.id not in ALLOWED_USER_IDS:
            logging.warning(f"Unauthorized user {event.from_user.id} tried to use the bot")
            return
        return await handler(event, data)


class RateLimitMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: Message, data: dict):
        if not event.from_user:
            return await handler(event, data)

        uid = event.from_user.id
        now = time.time()
        timestamps = _rate_limit_store.get(uid, [])
        timestamps = [ts for ts in timestamps if now - ts < RATE_LIMIT_WINDOW]

        if len(timestamps) >= RATE_LIMIT_MAX:
            await event.answer("⏳ Çok hızlı komut gönderiyorsun. Lütfen biraz bekle.")
            return

        timestamps.append(now)
        _rate_limit_store[uid] = timestamps
        return await handler(event, data)


dp.message.middleware(PrivateModeMiddleware())
dp.message.middleware(RateLimitMiddleware())
dp.callback_query.middleware(PrivateModeMiddleware())

# Prompts whose choice is already being handled, so a double tap starts one job.
_handled_prompts: set[tuple[int, int]] = set()


@dp.message(CommandStart())
async def command_start_handler(message: Message) -> None:
    await message.answer(
        "DMS'ye (Dormhi Media Server) hoş geldiniz!\n\n"
        "Bana doğrudan bir link gönderin, ne yapmak istediğinizi sorayım.\n\n"
        "Komutlar:\n"
        "/download <url> - Sormadan indirir ve gerekirse dönüştürür.\n"
        "/jobs - Aktif işlerinizi listeler.\n"
        "/help - Sistem çalışma mantığını gösterir.\n"
        "Veya doğrudan bana bir video göndererek onarım/optimizasyon başlatabilirsiniz."
    )


@dp.message(Command("help"))
async def command_help_handler(message: Message) -> None:
    help_text = (
        "🤖 *DMS (Dormhi Media Server) Çalışma Mantığı*\n\n"
        "Ben, cihazınızı yormadan videolarınızı sunucuda indirip, "
        "en iyi ve sorunsuz kaliteye getiren medya asistanınızım.\n\n"
        "🔗 *Doğrudan Link Gönderme*\n"
        "Linki yapıştırın, ben seçenekleri sorayım:\n"
        "• İndir: en iyi kalite, dosyaya dokunulmaz.\n"
        "• İndir + Dönüştür: en iyi kalite, gerekirse h264/aac yapılır.\n"
        "• Kalite seç: seçilen çözünürlükte indirir, gerekirse dönüştürür.\n\n"
        "📥 *Sormadan İndirme (/download <link>)*\n"
        "1. Gönderdiğiniz linki analiz eder (Kick, YouTube vb.).\n"
        "2. Arka planda sunucuya indirir.\n"
        "3. İnen videoyu inceler, uyumsuzluk varsa düzeltir.\n\n"
        "🛠 *Onarım (Doğrudan Video Gönderme)*\n"
        "Eğer bana herhangi bir bozuk/uyumsuz video dosyası yollarsanız, "
        "bunu analiz edip donanım dostu, optimize edilmiş (h264/aac) formata "
        "sokarak kütüphaneye kaydederim.\n\n"
        "📊 *Durum Takibi (/jobs)*\n"
        "Kuyruktaki veya işlenen dosyalarınızın ne durumda olduğunu bu komutla görebilirsiniz."
    )
    await message.answer(help_text, parse_mode="Markdown")


@dp.message(Command("download"))
async def command_download_handler(message: Message) -> None:
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer("Lütfen bir URL belirtin. Örnek: /download https://kick.com/...")
        return

    url = args[1].strip()

    db = SessionLocal()
    try:
        job = Job(original_url=url, chat_id=str(message.chat.id), state=JobState.PENDING)
        db.add(job)
        db.commit()
        db.refresh(job)

        status_message = await message.answer(f"⏳ İş #{job.id} kuyruğa alındı.")
        job.telegram_status_message_id = status_message.message_id
        db.commit()
        process_media_job.delay(job.id)
    except Exception as e:
        await message.answer(f"Hata oluştu: {safe_error_summary(e)}")
    finally:
        db.close()


@dp.message(Command("jobs"))
async def command_jobs_handler(message: Message) -> None:
    db = SessionLocal()
    try:
        db.expire_all()
        jobs = db.query(Job).filter(Job.state.in_([JobState.PENDING, JobState.DOWNLOADING, JobState.PROCESSING])).all()
        if not jobs:
            await message.answer("Şu an aktif bir iş bulunmuyor.")
            return

        text = "Aktif İşler:\n"
        for j in jobs:
            text += f"ID: {j.id} | Durum: {j.state.value} | URL: {str(j.original_url)[:30]}...\n"

        await message.answer(text)
    finally:
        db.close()


@dp.message(F.video)
async def handle_video_upload(message: Message) -> None:
    file_id = message.video.file_id
    filename = message.video.file_name or f"{file_id}.mp4"
    dest_path = os.path.join(DOWNLOAD_DIR, filename)

    db = SessionLocal()
    job = Job(
        original_url=f"Telegram upload: {filename}",
        chat_id=str(message.chat.id),
        file_path=dest_path,
        state=JobState.PENDING,
    )
    try:
        db.add(job)
        db.commit()
        db.refresh(job)
        status_message = await message.answer(f"⏳ İş #{job.id}: video Telegram'dan alınıyor...")
        job.telegram_status_message_id = status_message.message_id
        db.commit()
    except Exception as e:
        db.rollback()
        await message.answer(f"Hata oluştu: {safe_error_summary(e)}")
        return
    finally:
        db.close()

    try:
        tg_file = await bot.get_file(file_id)
        await bot.download_file(tg_file.file_path, dest_path)
    except Exception as e:
        logging.error(f"Failed to download Telegram file {file_id}: {e}")
        db = SessionLocal()
        try:
            failed_job = db.query(Job).filter(Job.id == job.id).first()
            if failed_job:
                failed_job.state = JobState.FAILED
                failed_job.error_message = safe_error_summary(e)
                db.commit()
        finally:
            db.close()
        try:
            await status_message.edit_text(
                f"❌ İş #{job.id} başarısız.\nNeden: {safe_error_summary(e)}"
            )
        except Exception:
            logging.exception("Could not update Telegram upload status")
        return

    try:
        process_media_job.delay(job.id)
        await status_message.edit_text(f"⏳ İş #{job.id} kuyruğa alındı.")
    except Exception as e:
        db = SessionLocal()
        try:
            failed_job = db.query(Job).filter(Job.id == job.id).first()
            if failed_job:
                failed_job.state = JobState.FAILED
                failed_job.error_message = safe_error_summary(e)
                db.commit()
        finally:
            db.close()
        try:
            await status_message.edit_text(
                f"❌ İş #{job.id} başlatılamadı.\nNeden: {safe_error_summary(e)}"
            )
        except Exception:
            logging.exception("Could not update Telegram upload status")


@dp.message(F.text | F.caption)
async def handle_link_message(message: Message) -> None:
    if (message.text or "").startswith("/"):
        return
    for url in extract_urls(message)[:MAX_LINKS_PER_MESSAGE]:
        await message.reply(build_prompt(url), reply_markup=main_keyboard())


@dp.callback_query(F.data.startswith("link:"))
async def handle_link_choice(callback: CallbackQuery) -> None:
    prompt = callback.message
    url = url_from_prompt(getattr(prompt, "text", None))
    if not url:
        await callback.answer("Bu mesajın süresi dolmuş, linki tekrar gönderin.", show_alert=True)
        return

    choice = callback.data.removeprefix("link:")
    if choice in ("quality", "back"):
        await callback.answer()
        keyboard = quality_keyboard() if choice == "quality" else main_keyboard()
        await prompt.edit_reply_markup(reply_markup=keyboard)
        return

    if choice != "cancel" and choice not in DOWNLOAD_OPTIONS:
        await callback.answer("Geçersiz seçenek.")
        return

    prompt_key = (prompt.chat.id, prompt.message_id)
    if prompt_key in _handled_prompts:
        await callback.answer("Bu seçim zaten işleniyor.")
        return
    _handled_prompts.add(prompt_key)
    await callback.answer()

    if choice == "cancel":
        await prompt.edit_text("❎ İptal edildi.")
        return

    option = DOWNLOAD_OPTIONS[choice]
    db = SessionLocal()
    job = None
    try:
        # The prompt itself becomes the job's status message.
        job = Job(
            original_url=url,
            chat_id=str(prompt.chat.id),
            telegram_status_message_id=prompt.message_id,
            state=JobState.PENDING,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        await prompt.edit_text(f"⏳ İş #{job.id} kuyruğa alındı.\nSeçim: {option.label}")
        process_media_job.delay(job.id, **option.task_kwargs)
    except Exception as e:
        logging.exception("Could not start job from link prompt")
        db.rollback()
        if job is not None and job.id is not None:
            job.state = JobState.FAILED
            job.error_message = safe_error_summary(e)
            db.commit()
        await prompt.answer(f"Hata oluştu: {safe_error_summary(e)}")
    finally:
        db.close()


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
