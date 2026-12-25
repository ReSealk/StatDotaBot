"""Сервис патчей: мониторинг Steam News, datafeed, разбор изменений и LLM-сводка."""

from __future__ import annotations

import hashlib
import html
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from config import (
    DEFAULT_BACKOFF_BASE_SECONDS,
    DEFAULT_BACKOFF_MAX_SECONDS,
    DEFAULT_HTTP_MAX_ATTEMPTS,
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    DOTA_PATCH_DATAFEED_DAILY_LIMIT,
    DOTA_PATCH_DATAFEED_PATH,
    DOTA_PATCH_DATAFEED_RPM,
    DOTA_PATCHES_PAGE_URL,
    PATCH_LANGUAGE,
    PATCH_RAW_CONTENT_LIMIT,
    PATCH_SOURCE_STEAM_NEWS,
)
from db.repositories.patches import PatchRepository
from models.patches import (
    AbilityChange,
    HeroPatchChanges,
    PatchState,
    SteamNewsItem,
    SubsectionChanges,
)
from services.http import HttpClient
from services.llm import LLMService
from services.rate_limiter import RateLimiter
from services.steam import SteamService, extract_patch_version, is_patch_news
from utils.errors import ExternalAPIError, RateLimitExceeded
from utils.text import clean_steam_content, truncate

logger = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")
_BREAK_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


# ---------------------------------------------------------------------------
# Парсинг datafeed
# ---------------------------------------------------------------------------


def _note_text(raw: Any) -> str:
    """Достаёт текст заметки из строки или dict datafeed, убирая `<br>` и теги."""
    indent = 0
    if isinstance(raw, dict):
        note = raw.get("note") if raw.get("note") is not None else raw.get("text", "")
        try:
            indent = max(0, int(raw.get("indent_level") or 0))
        except (TypeError, ValueError):
            indent = 0
    elif isinstance(raw, str):
        note = raw
    else:
        return ""
    if not isinstance(note, str) or not note.strip():
        return ""
    text = html.unescape(note)
    text = _BREAK_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    lines = [line.strip() for line in text.splitlines()]
    cleaned_lines = [_MULTI_SPACE_RE.sub(" ", line) for line in lines if line.strip()]
    cleaned = "\n".join(cleaned_lines).strip()
    if not cleaned:
        return ""
    prefix = "  " * max(0, indent - 1)
    return prefix + cleaned


def _collect_notes(raw_notes: Any) -> list[str]:
    """Собирает список заметок из `[...]` или одиночного элемента."""
    if raw_notes is None:
        return []
    items = raw_notes if isinstance(raw_notes, list) else [raw_notes]
    notes: list[str] = []
    for item in items:
        text = _note_text(item)
        if text:
            notes.append(text)
    return notes


def _parse_abilities(raw_abilities: Any) -> list[AbilityChange]:
    if not isinstance(raw_abilities, list):
        return []
    result: list[AbilityChange] = []
    for raw in raw_abilities:
        if not isinstance(raw, dict):
            continue
        ability_raw = raw.get("ability_id", raw.get("id", 0))
        try:
            ability_id = int(ability_raw)
        except (TypeError, ValueError):
            ability_id = 0
        notes = _collect_notes(
            raw.get("ability_notes")
            if raw.get("ability_notes") is not None
            else raw.get("notes")
        )
        if not notes:
            continue
        result.append(AbilityChange(ability_id=ability_id, notes=notes))
    return result


def _parse_subsections(raw_subsections: Any) -> list[SubsectionChanges]:
    if not isinstance(raw_subsections, list):
        return []
    subsections: list[SubsectionChanges] = []
    for raw in raw_subsections:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "Подраздел").strip()
        subsection = SubsectionChanges(
            title=title,
            general_notes=_collect_notes(raw.get("general_notes")),
            talent_notes=_collect_notes(raw.get("talent_notes")),
            abilities=_parse_abilities(raw.get("abilities")),
        )
        if (
            subsection.general_notes
            or subsection.talent_notes
            or subsection.abilities
        ):
            subsections.append(subsection)
    return subsections


def parse_general_notes(datafeed: Any) -> list[tuple[str, list[str]]]:
    """Возвращает секции `general_notes` в виде `(заголовок, заметки)`."""
    if not isinstance(datafeed, dict):
        return []
    raw_sections = datafeed.get("general_notes")
    if not isinstance(raw_sections, list):
        return []
    sections: list[tuple[str, list[str]]] = []
    for raw in raw_sections:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "Общие изменения").strip()
        notes = _collect_notes(raw.get("generic") or raw.get("notes"))
        if notes:
            sections.append((title, notes))
    return sections


def parse_hero_changes(datafeed: Any, hero_id: int) -> HeroPatchChanges:
    """Извлекает изменения конкретного героя из datafeed патча.

    Если герой отсутствует в datafeed, возвращает пустой `HeroPatchChanges`.
    Дублирующиеся записи одного героя объединяются.
    """
    empty = HeroPatchChanges(hero_id=hero_id)
    if not isinstance(datafeed, dict):
        return empty
    raw_heroes = datafeed.get("heroes")
    if not isinstance(raw_heroes, list):
        return empty

    hero_notes: list[str] = []
    talent_notes: list[str] = []
    abilities: list[AbilityChange] = []
    abilities_by_id: dict[int, AbilityChange] = {}
    subsections: list[SubsectionChanges] = []
    found = False

    for raw_hero in raw_heroes:
        if not isinstance(raw_hero, dict):
            continue
        try:
            raw_hero_id = int(raw_hero.get("hero_id"))
        except (TypeError, ValueError):
            continue
        if raw_hero_id != hero_id:
            continue
        found = True
        hero_notes.extend(_collect_notes(raw_hero.get("hero_notes")))
        talent_notes.extend(_collect_notes(raw_hero.get("talent_notes")))
        for ability in _parse_abilities(raw_hero.get("abilities")):
            existing = abilities_by_id.get(ability.ability_id)
            if existing is not None and ability.ability_id > 0:
                existing.notes.extend(ability.notes)
            else:
                abilities.append(ability)
                if ability.ability_id > 0:
                    abilities_by_id[ability.ability_id] = ability
        subsections.extend(_parse_subsections(raw_hero.get("subsections")))

    if not found:
        return empty
    return HeroPatchChanges(
        hero_id=hero_id,
        hero_notes=hero_notes,
        talent_notes=talent_notes,
        abilities=abilities,
        subsections=subsections,
    )


def _bullet_lines(notes: list[str]) -> list[str]:
    lines: list[str] = []
    for note in notes:
        parts = note.splitlines() or [note]
        lines.append(f"• {parts[0]}")
        for extra in parts[1:]:
            lines.append(f"  {extra}")
    return lines


def _ability_lines(abilities: list[AbilityChange]) -> list[str]:
    lines: list[str] = []
    for ability in abilities:
        if not ability.notes:
            continue
        title = (
            f"**Способность #{ability.ability_id}**"
            if ability.ability_id > 0
            else "**Способность**"
        )
        lines.append(title)
        lines.extend(_bullet_lines(ability.notes))
    return lines


def format_hero_change_lines(changes: HeroPatchChanges) -> list[str]:
    """Превращает изменения героя в строки для Embed (секции и пункты)."""
    lines: list[str] = []
    if changes.hero_notes:
        lines.append("**Общие изменения**")
        lines.extend(_bullet_lines(changes.hero_notes))
        lines.append("")
    if changes.talent_notes:
        lines.append("**Таланты**")
        lines.extend(_bullet_lines(changes.talent_notes))
        lines.append("")
    ability_lines = _ability_lines(changes.abilities)
    if ability_lines:
        lines.append("**Способности**")
        lines.extend(ability_lines)
        lines.append("")
    for subsection in changes.subsections:
        lines.append(f"**{subsection.title}**")
        if subsection.general_notes:
            lines.append("_Общие изменения:_")
            lines.extend(_bullet_lines(subsection.general_notes))
        if subsection.talent_notes:
            lines.append("_Таланты:_")
            lines.extend(_bullet_lines(subsection.talent_notes))
        if subsection.abilities:
            sub_ability_lines = _ability_lines(subsection.abilities)
            if sub_ability_lines:
                lines.append("_Способности:_")
                lines.extend(sub_ability_lines)
        lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return lines


# ---------------------------------------------------------------------------
# Сервис
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PatchUpdate:
    """Готовый к публикации патч (ещё не сохранённый в БД)."""

    state: PatchState


@dataclass(frozen=True, slots=True)
class HeroChangesResult:
    """Результат поиска изменений героя в последнем патче."""

    hero_id: int
    changes: HeroPatchChanges
    datafeed_available: bool
    version: str | None


class PatchService:
    """Проверка новых патчей, подготовка Embed-данных и разбор datafeed."""

    def __init__(
        self,
        *,
        steam: SteamService,
        repository: PatchRepository,
        llm: LLMService | None = None,
        notify_on_first_run: bool = False,
        datafeed_http: HttpClient | None = None,
        timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        max_attempts: int = DEFAULT_HTTP_MAX_ATTEMPTS,
        backoff_base: float = DEFAULT_BACKOFF_BASE_SECONDS,
        backoff_max: float = DEFAULT_BACKOFF_MAX_SECONDS,
    ) -> None:
        self._steam = steam
        self._repository = repository
        self._llm = llm
        self._notify_on_first_run = notify_on_first_run
        self._owns_datafeed_http = datafeed_http is None
        if datafeed_http is None:
            limiter = RateLimiter(
                "DotaPatch",
                requests_per_minute=DOTA_PATCH_DATAFEED_RPM,
                requests_per_day=DOTA_PATCH_DATAFEED_DAILY_LIMIT,
                max_wait_seconds=30.0,
            )
            datafeed_http = HttpClient(
                base_url="https://www.dota2.com",
                service_name="DotaPatch",
                limiter=limiter,
                timeout=timeout_seconds,
                max_attempts=max(1, min(max_attempts, 3)),
                backoff_base=backoff_base,
                backoff_max=backoff_max,
            )
        self._datafeed_http = datafeed_http

    @property
    def repository(self) -> PatchRepository:
        return self._repository

    async def close(self) -> None:
        if self._owns_datafeed_http:
            await self._datafeed_http.close()

    @staticmethod
    def compute_hash(item: SteamNewsItem) -> str:
        """Хэш содержимого новости: gid + заголовок + дата + текст."""
        payload = f"{item.gid}\n{item.title}\n{item.date}\n{item.contents}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _url_for(item: SteamNewsItem, version: str | None) -> str:
        if item.url:
            return item.url
        if version:
            return f"{DOTA_PATCHES_PAGE_URL}/{version}"
        return DOTA_PATCHES_PAGE_URL

    async def fetch_datafeed(self, version: str | None) -> dict[str, Any] | None:
        """Скачивает datafeed патча; при любой ошибке возвращает `None`."""
        if not version:
            return None
        try:
            payload = await self._datafeed_http.get_json(
                DOTA_PATCH_DATAFEED_PATH,
                params={"version": version, "language": PATCH_LANGUAGE},
            )
        except (ExternalAPIError, RateLimitExceeded) as exc:
            logger.warning("Не удалось получить datafeed для %s: %s", version, exc)
            return None
        except Exception:  # pragma: no cover - защита от неожиданного сбоя
            logger.exception("Неожиданная ошибка при загрузке datafeed %s", version)
            return None
        if not isinstance(payload, dict):
            logger.warning("datafeed для %s имеет неожиданный формат", version)
            return None
        if payload.get("success") is False:
            logger.warning("datafeed для %s сообщил success=false", version)
            return None
        return payload

    async def _build_state(self, item: SteamNewsItem) -> PatchState:
        version = extract_patch_version(item.title)
        raw_text = clean_steam_content(item.contents)
        datafeed = await self.fetch_datafeed(version) if version else None

        summary: str | None = None
        if self._llm is not None and self._llm.enabled and raw_text:
            summary = await self._llm.summarize_patch(
                title=item.title, version=version, text=raw_text
            )
        if not summary:
            summary = truncate(raw_text, PATCH_RAW_CONTENT_LIMIT) or item.title

        published_at = (
            datetime.fromtimestamp(item.date, tz=timezone.utc)
            if item.date
            else datetime.now(timezone.utc)
        )
        return PatchState(
            source=PATCH_SOURCE_STEAM_NEWS,
            external_id=str(item.gid),
            version=version,
            title=item.title,
            url=self._url_for(item, version),
            published_at=published_at,
            content_hash=self.compute_hash(item),
            summary=summary,
            raw_content=raw_text,
            datafeed_json=(
                json.dumps(datafeed, ensure_ascii=False) if datafeed is not None else None
            ),
            updated_at=datetime.now(timezone.utc),
        )

    async def check_and_prepare(self) -> PatchUpdate | None:
        """Проверяет новости и возвращает патч для публикации.

        - Если патч уже обработан — `None`.
        - Первый запуск без `notify_on_first_run` — сохраняет состояние (seed)
          и возвращает `None`, чтобы не присылать уведомление о старом патче.
        - Иначе возвращает `PatchUpdate`, но НЕ сохраняет его: состояние
          сохраняется вызывающим кодом только после успешной отправки.
        """
        item = await self._steam.get_latest_patch_news()
        item_hash = self.compute_hash(item)
        stored = await self._repository.get_state(PATCH_SOURCE_STEAM_NEWS)
        if stored is not None and stored.content_hash == item_hash:
            return None

        state = await self._build_state(item)
        if stored is None and not self._notify_on_first_run:
            await self._repository.save_state(state)
            logger.info(
                "Первый запуск: состояние патча зафиксировано без уведомления (%s, version=%s)",
                state.title,
                state.version,
            )
            return None

        logger.info(
            "Обнаружен новый патч: %s (version=%s, datafeed=%s)",
            state.title,
            state.version,
            "да" if state.datafeed_json else "нет",
        )
        return PatchUpdate(state=state)

    async def commit_state(self, state: PatchState) -> None:
        """Сохраняет состояние патча (вызывается после успешной отправки)."""
        await self._repository.save_state(state)

    async def get_latest_state(self) -> PatchState | None:
        """Возвращает актуальное состояние для `/patch latest`.

        Если в БД уже есть состояние, но в Steam появился новый патч, вернёт
        свежие данные без сохранения (их опубликует фоновый цикл).
        """
        try:
            update = await self.check_and_prepare()
        except ExternalAPIError as exc:
            logger.warning("Не удалось проверить свежие патчи: %s", exc)
            return await self._repository.get_state(PATCH_SOURCE_STEAM_NEWS)
        if update is not None:
            return update.state
        return await self._repository.get_state(PATCH_SOURCE_STEAM_NEWS)

    @staticmethod
    def _load_datafeed(state: PatchState) -> dict[str, Any] | None:
        if not state.datafeed_json:
            return None
        try:
            parsed = json.loads(state.datafeed_json)
        except json.JSONDecodeError:
            logger.warning("Повреждённый datafeed_json в состоянии патча")
            return None
        return parsed if isinstance(parsed, dict) else None

    async def _find_latest_versioned_datafeed(self) -> tuple[dict[str, Any] | None, str | None]:
        """Ищет datafeed последнего патча с версией в заголовке.

        Нужен для `/patch hero`, когда самая свежая новость — hotfix-апдейт без
        номера версии (например, «Dota 2 Update - 12/7/2026»).
        """
        try:
            news = await self._steam.get_news()
        except (ExternalAPIError, RateLimitExceeded) as exc:
            logger.warning("Не удалось получить новости Steam для поиска версии: %s", exc)
            return None, None
        ordered = sorted(
            news,
            key=lambda item: (item.date, int(item.gid) if item.gid.isdigit() else 0),
            reverse=True,
        )
        for item in ordered:
            if not is_patch_news(item):
                continue
            version = extract_patch_version(item.title)
            if not version:
                continue
            datafeed = await self.fetch_datafeed(version)
            if datafeed is not None:
                return datafeed, version
        return None, None

    async def extract_hero_changes(
        self, state: PatchState, hero_id: int
    ) -> HeroChangesResult:
        """Возвращает изменения героя из datafeed последнего патча.

        Если у самого свежего патча нет версии/datafeed (hotfix-апдейт),
        используется datafeed последнего патча с версией в заголовке.
        """
        datafeed = self._load_datafeed(state)
        version = state.version
        if datafeed is None and state.version:
            datafeed = await self.fetch_datafeed(state.version)
        if datafeed is None:
            datafeed, version = await self._find_latest_versioned_datafeed()
        if datafeed is None:
            return HeroChangesResult(
                hero_id=hero_id,
                changes=HeroPatchChanges(hero_id=hero_id),
                datafeed_available=False,
                version=version,
            )
        changes = parse_hero_changes(datafeed, hero_id)
        if not version:
            raw_version = datafeed.get("patch_number") or datafeed.get("patch_name")
            if isinstance(raw_version, str) and raw_version.strip():
                version = raw_version.strip().lower()
        return HeroChangesResult(
            hero_id=hero_id,
            changes=changes,
            datafeed_available=True,
            version=version,
        )
