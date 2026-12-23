import asyncio
import os
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.types import Chat, Message, MessageEntity

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123456:test-token")

from app.telegram import links


def make_message(text, *entities):
    return Message(
        message_id=1,
        date=datetime.now(),
        chat=Chat(id=1, type="private"),
        text=text,
        entities=list(entities),
    )


def url_entity(text, url):
    offset = len(text[:text.index(url)].encode("utf-16-le")) // 2
    return MessageEntity(type="url", offset=offset, length=len(url))


def test_extract_urls_handles_emoji_missing_scheme_and_duplicates():
    text = "🎬 bak https://youtu.be/abc ve kick.com/x/videos/1"
    entities = [url_entity(text, "https://youtu.be/abc"), url_entity(text, "kick.com/x/videos/1")]
    message = make_message(text, *entities, entities[0])

    assert links.extract_urls(message) == ["https://youtu.be/abc", "https://kick.com/x/videos/1"]


def test_extract_urls_ignores_filenames_and_plain_text():
    assert links.extract_urls(make_message("main.py", url_entity("main.py", "main.py"))) == []
    assert links.extract_urls(make_message("merhaba")) == []


def test_prompt_round_trips_url():
    url = "https://example.com/v?a=1&b=(x)#t=3"
    assert links.url_from_prompt(links.build_prompt(url)) == url
    assert links.url_from_prompt("⏳ İş #1 kuyruğa alındı.") is None
    assert links.url_from_prompt(None) is None


def test_every_button_fits_callback_limit():
    for keyboard in (links.main_keyboard(), links.quality_keyboard()):
        for row in keyboard.inline_keyboard:
            for button in row:
                assert len(button.callback_data.encode()) <= 64


@pytest.fixture
def bot_module(monkeypatch):
    from app.telegram import bot

    session = MagicMock()
    session.refresh.side_effect = lambda job: setattr(job, "id", 7)
    monkeypatch.setattr(bot, "SessionLocal", lambda: session)
    monkeypatch.setattr(bot, "process_media_job", MagicMock())
    bot._handled_prompts.clear()
    return bot


def make_callback(choice, text=None):
    prompt = SimpleNamespace(
        text=text or links.build_prompt("https://youtu.be/abc"),
        chat=SimpleNamespace(id=1),
        message_id=99,
        edit_text=AsyncMock(),
        edit_reply_markup=AsyncMock(),
        answer=AsyncMock(),
    )
    return SimpleNamespace(data=f"link:{choice}", message=prompt, answer=AsyncMock())


@pytest.mark.parametrize("choice, kwargs", [
    ("raw", {"convert": False, "name_suffix": "_original"}),
    ("convert", {}),
    ("720", {"max_height": 720, "name_suffix": "_720p"}),
])
def test_choice_starts_one_job_even_when_tapped_twice(bot_module, choice, kwargs):
    callback = make_callback(choice)

    async def tap_twice():
        await asyncio.gather(
            bot_module.handle_link_choice(callback), bot_module.handle_link_choice(callback)
        )

    asyncio.run(tap_twice())
    bot_module.process_media_job.delay.assert_called_once_with(7, **kwargs)


@pytest.mark.parametrize("choice", ["quality", "back", "cancel", "bogus"])
def test_other_buttons_do_not_start_a_job(bot_module, choice):
    asyncio.run(bot_module.handle_link_choice(make_callback(choice)))
    bot_module.process_media_job.delay.assert_not_called()


def test_unauthorized_callback_is_blocked(bot_module):
    handler = AsyncMock()
    event = SimpleNamespace(from_user=SimpleNamespace(id=-1))
    asyncio.run(bot_module.PrivateModeMiddleware()(handler, event, {}))
    handler.assert_not_awaited()


@pytest.mark.parametrize("max_height, suffix", [(720, "_720p"), (None, "")])
def test_downloader_applies_quality_and_suffix(monkeypatch, tmp_path, max_height, suffix):
    from app.plugins.downloaders import ytdlp_base

    captured = {}

    class FakeYDL:
        def __init__(self, opts):
            captured.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download):
            return None

    monkeypatch.setattr(ytdlp_base.yt_dlp, "YoutubeDL", FakeYDL)
    from app.plugins.downloaders.youtube import YouTubeDownloader

    YouTubeDownloader().download("u", str(tmp_path), max_height=max_height, name_suffix=suffix)
    assert captured["outtmpl"].endswith(f"%(id)s{suffix}.%(ext)s")
    assert captured.get("format_sort") == ([f"res:{max_height}"] if max_height else None)
