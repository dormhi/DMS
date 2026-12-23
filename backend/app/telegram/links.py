"""Link detection and the download-option prompt shown for plain links."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message


MAX_LINKS_PER_MESSAGE = 5
PROMPT_PREFIX = "🔗 "
QUALITIES = (1080, 720, 480, 360)


@dataclass(frozen=True)
class DownloadOption:
    label: str
    task_kwargs: dict[str, Any] = field(default_factory=dict)


DOWNLOAD_OPTIONS: dict[str, DownloadOption] = {
    "raw": DownloadOption("⬇️ İndir", {"convert": False, "name_suffix": "_original"}),
    "convert": DownloadOption("🛠 İndir + Dönüştür"),
    **{
        str(height): DownloadOption(
            f"🎞 {height}p", {"max_height": height, "name_suffix": f"_{height}p"}
        )
        for height in QUALITIES
    },
}


def extract_urls(message: Message) -> list[str]:
    """Return the unique http(s) links Telegram detected in a text or caption."""
    text = message.text or message.caption or ""
    urls = []
    for entity in message.entities or message.caption_entities or []:
        if entity.type == "text_link":
            url = entity.url or ""
        elif entity.type == "url":
            url = entity.extract_from(text)
            # Telegram also marks names like "main.py" as links; without a
            # scheme only accept something that has a path.
            if "://" not in url and "/" in url:
                url = f"https://{url}"
        else:
            continue
        if url.lower().startswith(("http://", "https://")):
            urls.append(url)
    return list(dict.fromkeys(urls))


def build_prompt(url: str) -> str:
    # The URL lives in the prompt because callback data is limited to 64 bytes.
    # This also keeps the buttons working after a bot restart.
    return f"{PROMPT_PREFIX}{url}\n\nBu linkle ne yapmak istersin?"


def url_from_prompt(text: str | None) -> str | None:
    first_line = (text or "").split("\n", 1)[0]
    if not first_line.startswith(PROMPT_PREFIX):
        return None
    return first_line.removeprefix(PROMPT_PREFIX).strip() or None


def _button(text: str, choice: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=f"link:{choice}")


def main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [_button(DOWNLOAD_OPTIONS["raw"].label, "raw")],
        [_button(DOWNLOAD_OPTIONS["convert"].label, "convert")],
        [_button("🎞 Kalite seç", "quality")],
        [_button("❌ İptal", "cancel")],
    ])


def quality_keyboard() -> InlineKeyboardMarkup:
    buttons = [_button(DOWNLOAD_OPTIONS[str(h)].label, str(h)) for h in QUALITIES]
    return InlineKeyboardMarkup(inline_keyboard=[
        buttons[:2],
        buttons[2:],
        [_button("◀️ Geri", "back")],
    ])
