"""Cog патчей: фоновый мониторинг Steam News и команды `/patch ...`."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import (
    EMBED_COLOR_PATCH,
    EMBED_DESCRIPTION_LIMIT,
    PATCH_CHECK_SECONDS,
    PATCH_HERO_MAX_EMBEDS,
    PATCH_HERO_SECTION_CHAR_LIMIT,
)
from models.patches import PatchState
from services.patches import HeroChangesResult, format_hero_change_lines
from utils.embeds import info_embed
from utils.errors import ExternalAPIError, RateLimitExceeded
from utils.text import chunk_lines, format_discord_timestamp, truncate

if TYPE_CHECKING:
    from bot.main import DotaBot

logger = logging.getLogger(__name__)


def build_patch_embed(state: PatchState) -> discord.Embed:
    """Embed новости о патче: заголовок, дата, ссылка, версия и сводка."""
    description = state.summary or truncate(state.raw_content, EMBED_DESCRIPTION_LIMIT) or "Без описания."
    embed = discord.Embed(
        title=f"🩹 {truncate(state.title, 250)}",
        description=truncate(description, EMBED_DESCRIPTION_LIMIT),
        color=EMBED_COLOR_PATCH,
        url=state.url or None,
    )
    embed.add_field(name="Версия", value=f"`{state.version}`" if state.version else "не указана", inline=True)
    embed.add_field(
        name="Дата",
        value=format_discord_timestamp(state.published_at, "F"),
        inline=True,
    )
    if state.url:
        embed.add_field(name="Ссылка", value=f"[Открыть новость]({state.url})", inline=False)
    embed.set_footer(text="Источник: Steam News (Dota 2) · OpenDota/LLM-сводка с fallback на сырой текст")
    return embed


def build_hero_change_embeds(
    hero_name: str,
    state: PatchState,
    result: HeroChangesResult,
) -> list[discord.Embed]:
    """Собирает 1–N Embed с изменениями героя (разбивка по лимиту длины)."""
    lines = format_hero_change_lines(result.changes)
    if not lines:
        return []
    all_chunks = chunk_lines(lines, PATCH_HERO_SECTION_CHAR_LIMIT)
    chunks = all_chunks[:PATCH_HERO_MAX_EMBEDS]
    version_label = result.version or state.version or state.title
    embeds: list[discord.Embed] = []
    for index, chunk in enumerate(chunks):
        suffix = " (продолжение)" if index > 0 else ""
        embed = discord.Embed(
            title=truncate(f"🩹 {hero_name} — патч {version_label}{suffix}", 256),
            description=truncate(chunk, EMBED_DESCRIPTION_LIMIT),
            color=EMBED_COLOR_PATCH,
            url=(state.url or None) if index == 0 else None,
        )
        footer = f"Изменения героя в патче {version_label}"
        if index == len(chunks) - 1 and len(all_chunks) > PATCH_HERO_MAX_EMBEDS:
            footer += " · показана только часть изменений"
        embed.set_footer(text=truncate(footer, 2048))
        embeds.append(embed)
    return embeds


class PatchesCog(commands.Cog):
    """Мониторинг Steam News (раз в минуту) и `/patch latest`, `/patch hero`."""

    patch = app_commands.Group(name="patch", description="Патчи Dota 2")

    def __init__(self, bot: "DotaBot") -> None:
        super().__init__()
        self.bot = bot
        self._check_lock = asyncio.Lock()
        self._startup_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------
    # Жизненный цикл
    # ------------------------------------------------------------------

    async def cog_load(self) -> None:
        configured = int(self.bot.settings.patch_check_seconds)
        if configured > 0 and configured != PATCH_CHECK_SECONDS:
            self.patch_loop.change_interval(seconds=configured)
        self.patch_loop.start()
        self._startup_task = asyncio.create_task(self._startup_check())

    async def cog_unload(self) -> None:
        self.patch_loop.cancel()
        if self._startup_task is not None and not self._startup_task.done():
            self._startup_task.cancel()
        self._startup_task = None

    async def _startup_check(self) -> None:
        await self.bot.wait_until_ready()
        await self.run_patch_check()

    @tasks.loop(seconds=PATCH_CHECK_SECONDS)
    async def patch_loop(self) -> None:
        await self.run_patch_check()

    @patch_loop.before_loop
    async def _before_patch_loop(self) -> None:
        await self.bot.wait_until_ready()

    async def run_patch_check(self) -> None:
        """Публичная точка входа фоновой проверки (безопасна для повторных вызовов)."""
        if self._check_lock.locked():
            return
        async with self._check_lock:
            await self._run_patch_check_locked()

    async def _resolve_channel(self, channel_id: int) -> Any | None:
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                return None
        if not hasattr(channel, "send"):
            return None
        return channel

    async def _run_patch_check_locked(self) -> None:
        channel_id = self.bot.settings.patch_channel_id
        channel: Any | None = None
        if channel_id is not None:
            channel = await self._resolve_channel(channel_id)
            if channel is None:
                logger.warning(
                    "PATCH_CHANNEL_ID=%s недоступен — проверка патчей отложена до следующего тика",
                    channel_id,
                )
                return
        try:
            update = await self.bot.patch_service.check_and_prepare()
        except (ExternalAPIError, RateLimitExceeded) as exc:
            logger.warning("Проверка патчей не удалась: %s", exc)
            return
        except Exception:
            logger.exception("Неожиданная ошибка проверки патчей")
            return

        if update is None:
            return

        if channel is None:
            await self.bot.patch_service.commit_state(update.state)
            logger.info(
                "Новый патч «%s» (version=%s) обнаружен, но PATCH_CHANNEL_ID не задан — "
                "состояние сохранено без отправки",
                update.state.title,
                update.state.version,
            )
            return

        embed = build_patch_embed(update.state)
        try:
            message = await channel.send(embed=embed)
        except discord.HTTPException:
            logger.exception(
                "Не удалось отправить уведомление о патче «%s» — состояние не сохранено",
                update.state.title,
            )
            return
        await self.bot.patch_service.commit_state(update.state)
        logger.info(
            "Опубликован новый патч «%s» (version=%s, datafeed=%s) в канале %s (message_id=%s)",
            update.state.title,
            update.state.version,
            "да" if update.state.datafeed_json else "нет",
            channel_id,
            getattr(message, "id", "?"),
        )

    # ------------------------------------------------------------------
    # Команды
    # ------------------------------------------------------------------

    @patch.command(name="latest", description="Показать последний найденный патч Dota 2")
    async def patch_latest(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        state = await self.bot.patch_service.get_latest_state()
        if state is None:
            await interaction.followup.send(
                embed=info_embed(
                    "Патчи не найдены",
                    "Не удалось получить новости о патчах из Steam или OpenDota. Попробуйте позже.",
                )
            )
            return
        await interaction.followup.send(embed=build_patch_embed(state))

    @patch.command(name="hero", description="Показать изменения героя в последнем патче")
    @app_commands.describe(hero_name="Имя героя или алиас (например, Axe, Queen of Pain, AM)")
    async def patch_hero(self, interaction: discord.Interaction, hero_name: str) -> None:
        await interaction.response.defer()
        hero = await self.bot.catalog.resolve(hero_name)
        state = await self.bot.patch_service.get_latest_state()
        if state is None:
            await interaction.followup.send(
                embed=info_embed(
                    "Патчи не найдены",
                    "Не удалось получить данные о последнем патче. Попробуйте позже.",
                )
            )
            return
        result = await self.bot.patch_service.extract_hero_changes(state, hero.id)
        if not result.datafeed_available:
            await interaction.followup.send(
                embed=info_embed(
                    "Нет данных по героям",
                    f"Не удалось получить datafeed изменений героев для патча «{state.title}». "
                    "Попробуйте позже.",
                )
            )
            return
        if result.changes.is_empty:
            version_label = result.version or state.version or state.title
            await interaction.followup.send(
                embed=info_embed(
                    f"{hero.localized_name} не менялся",
                    f"В патче **{version_label}** изменений для героя **{hero.localized_name}** нет.",
                )
            )
            return
        embeds = build_hero_change_embeds(hero.localized_name, state, result)
        if not embeds:
            await interaction.followup.send(
                embed=info_embed(
                    f"{hero.localized_name} не менялся",
                    f"В последнем патче нет текстовых изменений для **{hero.localized_name}**.",
                )
            )
            return
        await interaction.followup.send(embed=embeds[0])
        for extra in embeds[1:]:
            await interaction.followup.send(embed=extra)


__all__ = ["PatchesCog", "build_patch_embed", "build_hero_change_embeds"]
