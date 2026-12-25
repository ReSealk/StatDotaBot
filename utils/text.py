"""Текстовые утилиты: очистка HTML/BBCode, обрезка, форматирование."""

from __future__ import annotations

import html
import re
from datetime import datetime
from html.parser import HTMLParser

_BBCODE_IMAGE_RE = re.compile(r"\[img\].*?\[/img\]", re.IGNORECASE | re.DOTALL)
_BBCODE_URL_RE = re.compile(r"\[url=[^\]]*\](.*?)\[/url\]", re.IGNORECASE | re.DOTALL)
_BBCODE_SIMPLE_URL_RE = re.compile(r"\[url\](.*?)\[/url\]", re.IGNORECASE | re.DOTALL)
_BBCODE_LIST_RE = re.compile(r"\[/?list\]", re.IGNORECASE)
_BBCODE_BULLET_RE = re.compile(r"\[\*\]", re.IGNORECASE)
_BBCODE_TAG_RE = re.compile(r"\[/?[a-z][a-z0-9]*(?:=[^\]]*)?\]", re.IGNORECASE)
_STEAM_IMAGE_TOKEN_RE = re.compile(r"\{STEAM_CLAN(?:_LOC)?_IMAGE\}/[^\s\]\[<]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


class _HTMLTextExtractor(HTMLParser):
    """Превращает HTML в плоский текст, сохраняя переносы блоков."""

    _BLOCK_TAGS = {"br", "p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "tr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"p", "div", "li", "h1", "h2", "h3", "h4", "tr"}:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def get_text(self) -> str:
        return "".join(self._parts)


def clean_html_text(raw: str | None) -> str:
    """Удаляет HTML-теги, декодирует сущности и нормализует пробелы."""
    if not raw:
        return ""
    parser = _HTMLTextExtractor()
    try:
        parser.feed(raw)
        parser.close()
        text = parser.get_text()
    except Exception:  # pragma: no cover - защита от редких кривых HTML
        text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    text = html.unescape(text).replace("\xa0", " ")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    text = "\n".join(line for line in lines if line)
    return _MULTI_NEWLINE_RE.sub("\n\n", text).strip()


def clean_steam_content(raw: str | None) -> str:
    """Очищает текст новости Steam от BBCode, HTML и служебных токенов."""
    if not raw:
        return ""
    text = _BBCODE_IMAGE_RE.sub("", raw)
    text = _STEAM_IMAGE_TOKEN_RE.sub("", text)
    text = _BBCODE_URL_RE.sub(r"\1", text)
    text = _BBCODE_SIMPLE_URL_RE.sub(r"\1", text)
    text = _BBCODE_LIST_RE.sub("\n", text)
    text = _BBCODE_BULLET_RE.sub("\n• ", text)
    text = _BBCODE_TAG_RE.sub("", text)
    text = clean_html_text(text)
    return _MULTI_NEWLINE_RE.sub("\n\n", text).strip()


def truncate(text: str, limit: int) -> str:
    """Обрезает строку до `limit` символов, добавляя многоточие."""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit == 1:
        return "…"
    return text[: limit - 1].rstrip() + "…"


def chunk_lines(lines: list[str], limit: int) -> list[str]:
    """Упаковывает строки в несколько блоков длиной не более `limit`."""
    if limit <= 1:
        return []
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for raw_line in lines:
        line = truncate(raw_line, limit)
        added_len = len(line) + (1 if current else 0)
        if current and current_len + added_len > limit:
            chunks.append("\n".join(current))
            current = [line]
            current_len = len(line)
        else:
            current.append(line)
            current_len += added_len
    if current:
        chunks.append("\n".join(current))
    return chunks


def format_duration(seconds: int | float) -> str:
    """Форматирует длительность: `MM:SS`, а начиная с часа — `H:MM:SS`."""
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_percent(value: float, digits: int = 1) -> str:
    """Форматирует процент с фиксированной точностью."""
    return f"{value:.{digits}f}%"


def format_discord_timestamp(dt: datetime, style: str = "f") -> str:
    """Возвращает Discord-разметку времени `<t:unix:style>`."""
    return f"<t:{int(dt.timestamp())}:{style}>"


def format_rank_tier(rank_tier: int | None) -> str:
    """Расшифровывает rank_tier OpenDota (например, 75 -> Divine 5)."""
    if not rank_tier or rank_tier < 10:
        return "Ранг неизвестен"
    medals = {
        1: "Herald",
        2: "Guardian",
        3: "Crusader",
        4: "Archon",
        5: "Legend",
        6: "Ancient",
        7: "Divine",
        8: "Immortal",
    }
    medal = medals.get(rank_tier // 10)
    if medal is None:
        return "Ранг неизвестен"
    if medal == "Immortal":
        return "Immortal"
    stars = rank_tier % 10
    return f"{medal} {stars}" if 1 <= stars <= 5 else medal


def slugify_identifier(value: str) -> str:
    """Нормализует Steam vanity URL / имя для сравнения."""
    return re.sub(r"[^a-z0-9]+", "", value.lower())
