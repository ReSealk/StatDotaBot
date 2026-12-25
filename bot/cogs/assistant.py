"""Cog оверлей-подсказок: `/draft`, `/item`, `/timers ...` и напоминания о рунах."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import (
    DRAFT_COUNTERS_PER_ENEMY,
    DRAFT_MAX_PICKS,
    DRAFT_MIN_MATCHUP_GAMES,
    EMBED_COLOR_DRAFT,
    EMBED_COLOR_STATS,
    EMBED_COLOR_TIMERS,
    EMBED_FIELD_VALUE_LIMIT,
    ITEM_STAGE_LABELS,
    TIMER_FIRST_DELAY_SECONDS,
    TIMER_LOOP_SECONDS,
    TIMER_REMINDER_EMBED_TITLE,
    TIMER_SCHEDULE_SECTIONS,
    TIMER_SHOW_FOOTER,
    TIMER_SHOW_TITLE,
)
from models.opendota import HeroMatchup
from services.analytics import (
    DraftRecommendation,
    build_draft_recommendations,
    describe_item_context,
    recommend_items,
)
from services.runes import plan_timer_tick
from utils.embeds import info_embed, success_embed
from utils.errors import UserError
from utils.text import format_discord_timestamp, format_percent, truncate

if TYPE_CHECKING:
    from bot.main import DotaBot

logger = logging.getLogger(__name__)

_TIMER_CHANNEL_TYPES = (discord.TextChannel, discord.Thread, discord.DMChannel)


class AssistantCog(commands.Cog):
    """Текстовые подсказки: драфт, предметы, таймеры (не GSI-оверлей)."""

    timers = app_commands.Group(name="timers", description="Таймеры рун Dota 2 и напоминания")

    def __init__(self, bot: "DotaBot") -> None:
        super().__init__()
        self.bot = bot

    # ------------------------------------------------------------------
    # Жизненный цикл цикла напоминаний
    # ------------------------------------------------------------------

    async def cog_load(self) -> None:
        self.timer_loop.start()

    async def cog_unload(self) -> None:
        self.timer_loop.cancel()

    @tasks.loop(seconds=TIMER_LOOP_SECONDS)
    async def timer_loop(self) -> None:
        try:
            await self._timer_tick()
        except Exception:
            logger.exception("Ошибка в цикле напоминаний о рунах")

    @timer_loop.before_loop
    async def _before_timer_loop(self) -> None:
        await self.bot.wait_until_ready()

    async def _timer_tick(self, *, now: datetime | None = None) -> None:
        current = now or datetime.now(timezone.utc)
        for timer in await self.bot.timers.list_active():
            if timer.next_reminder_at is None or timer.started_at is None:
                continue
            should_send, text, next_at = plan_timer_tick(
                timer.next_reminder_at, timer.started_at, current
            )
            if should_send and text:
                target = await self._get_channel(timer.channel_id)
                if target is None:
                    logger.warning("Канал %s для таймера рун недоступен", timer.channel_id)
                else:
                    embed = discord.Embed(
                        title=TIMER_REMINDER_EMBED_TITLE,
                        description=text,
                        color=EMBED_COLOR_TIMERS,
                    )
                    try:
                        await target.send(
                            embed=embed,
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                    except discord.NotFound:
                        logger.info("Канал таймера %s не найден — останавливаю", timer.channel_id)
                        await self.bot.timers.stop(timer.channel_id, now=current)
                        continue
                    except discord.HTTPException:
                        logger.warning(
                            "Не удалось отправить напоминание о рунах в канал %s",
                            timer.channel_id,
                            exc_info=True,
                        )
            if next_at != timer.next_reminder_at:
                await self.bot.timers.set_next_reminder(timer.channel_id, next_at, now=current)

    async def _get_channel(self, channel_id: int) -> Any | None:
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                return None
        if not hasattr(channel, "send"):
            return None
        return channel

    # ------------------------------------------------------------------
    # Вспомогательные методы
    # ------------------------------------------------------------------

    def _is_admin(self, interaction: discord.Interaction) -> bool:
        user = interaction.user
        guild = interaction.guild
        if not isinstance(user, discord.Member) or guild is None:
            return False
        if guild.owner_id == user.id or user.guild_permissions.administrator:
            return True
        role_id = self.bot.settings.admin_role_id
        if role_id is None:
            return False
        return any(role.id == role_id for role in user.roles)

    def _can_control_timer(self, interaction: discord.Interaction, started_by: int | None) -> bool:
        if started_by is None or started_by == interaction.user.id:
            return True
        return self._is_admin(interaction)

    async def _resolve_timer_channel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None,
    ) -> tuple[int, int, Any]:
        target: Any = channel if channel is not None else interaction.channel
        if target is None or not isinstance(target, _TIMER_CHANNEL_TYPES):
            raise UserError(
                "Укажите текстовый канал сервера или используйте команду в текстовом канале / ЛС."
            )
        guild_id = target.guild.id if isinstance(target, discord.abc.GuildChannel) else 0
        return int(target.id), int(guild_id), target

    @staticmethod
    def _hero_name(names: dict[int, Any], hero_id: int) -> str:
        hero = names.get(hero_id)
        if hero is None:
            return f"Герой #{hero_id}"
        return getattr(hero, "localized_name", None) or getattr(hero, "name", f"Герой #{hero_id}")

    # ------------------------------------------------------------------
    # /draft
    # ------------------------------------------------------------------

    @app_commands.command(
        name="draft",
        description="Подсказать контрпики на героев соперника (драфт-помощник)",
    )
    @app_commands.describe(
        picks=(
            f"Герои соперника через запятую/точку с запятой/слэш (до {DRAFT_MAX_PICKS}), "
            "например: `Axe, Lina, AM`"
        )
    )
    async def draft(self, interaction: discord.Interaction, picks: str) -> None:
        await interaction.response.defer()
        enemies = await self.bot.catalog.resolve_many(picks, max_picks=DRAFT_MAX_PICKS)
        if not enemies:
            raise UserError("Укажите хотя бы одного героя соперника, например `Axe, Lina`.")

        use_stratz = self.bot.stratz.enabled

        async def fetch(hero_id: int) -> tuple[list[HeroMatchup], bool]:
            if use_stratz:
                stratz_rows = await self.bot.stratz.get_hero_matchups(hero_id)
                if stratz_rows is not None:
                    return stratz_rows, True
            rows = await self.bot.opendota.get_hero_matchups(hero_id)
            return rows, False

        fetched = await asyncio.gather(*(fetch(hero.id) for hero in enemies))
        matchups_by_enemy = {hero.id: rows for hero, (rows, _) in zip(enemies, fetched)}
        stratz_flags = [used for _, used in fetched]
        if all(stratz_flags):
            source = "STRATZ"
        elif any(stratz_flags):
            source = "STRATZ + OpenDota (fallback)"
        else:
            source = "OpenDota"

        recommendation = build_draft_recommendations(
            [hero.id for hero in enemies],
            matchups_by_enemy,
        )
        try:
            names = await self.bot.catalog.by_id()
        except Exception:  # pragma: no cover - подписи не должны ломать ответ
            logger.warning("Не удалось загрузить имена героев для /draft", exc_info=True)
            names = {}

        embed = self._build_draft_embed(enemies, recommendation, names, source)
        await interaction.followup.send(embed=embed)

    def _build_draft_embed(
        self,
        enemies: list[Any],
        recommendation: DraftRecommendation,
        names: dict[int, Any],
        source: str,
    ) -> discord.Embed:
        embed = discord.Embed(
            title="🎯 Контрпики на драфт",
            color=EMBED_COLOR_DRAFT,
            description="Соперники: " + ", ".join(f"**{hero.localized_name}**" for hero in enemies),
        )
        for enemy_block in recommendation.per_enemy:
            enemy_name = self._hero_name(names, enemy_block.enemy_hero_id)
            if enemy_block.candidates:
                lines = [
                    f"• {self._hero_name(names, candidate.hero_id)} — "
                    f"**{format_percent(candidate.win_rate)}** ({candidate.games} игр)"
                    for candidate in enemy_block.candidates[:DRAFT_COUNTERS_PER_ENEMY]
                ]
                value = "\n".join(lines)
            else:
                value = (
                    f"Нет матчапов с выборкой ≥ {DRAFT_MIN_MATCHUP_GAMES} игр. "
                    "Попробуйте позже или проверьте другого героя."
                )
            embed.add_field(
                name=truncate(f"Против {enemy_name}", 256),
                value=truncate(value, EMBED_FIELD_VALUE_LIMIT),
                inline=False,
            )
        if recommendation.overall:
            overall_lines = [
                f"• {self._hero_name(names, candidate.hero_id)} — "
                f"**{format_percent(candidate.win_rate)}** ({candidate.games} игр суммарно)"
                for candidate in recommendation.overall
            ]
            overall_value = "\n".join(overall_lines)
        else:
            overall_value = "Недостаточно данных для суммарного рейтинга."
        embed.add_field(
            name="Лучшие против всех соперников",
            value=truncate(overall_value, EMBED_FIELD_VALUE_LIMIT),
            inline=False,
        )
        embed.set_footer(
            text=truncate(
                f"Источник: {source} · мин. выборка: {DRAFT_MIN_MATCHUP_GAMES} матчей на матчап · "
                "это статистика, а не гарантия победы",
                2048,
            )
        )
        return embed

    # ------------------------------------------------------------------
    # /item
    # ------------------------------------------------------------------

    @app_commands.command(
        name="item",
        description="Подсказать предметы для героя под ситуацию (текстовая подсказка)",
    )
    @app_commands.describe(
        hero="Имя героя или алиас (например, Axe, Queen of Pain)",
        situation="Ситуация и стадия: например `против магии, мид` или `физик лейт` или `выживаемость`",
    )
    async def item(self, interaction: discord.Interaction, hero: str, situation: str) -> None:
        await interaction.response.defer()
        hero_obj = await self.bot.catalog.resolve(hero)
        popularity, items_by_id = await asyncio.gather(
            self.bot.opendota.get_item_popularity(hero_obj.id),
            self.bot.opendota.get_items(),
        )
        recommendations = recommend_items(hero_obj.id, situation, popularity, items_by_id)
        if not recommendations.items:
            await interaction.followup.send(
                embed=info_embed(
                    f"Предметы: {hero_obj.localized_name}",
                    "OpenDota не вернул статистику популярности предметов для этого героя. "
                    "Попробуйте позже.",
                )
            )
            return

        embed = discord.Embed(
            title=f"🧪 Предметы: {hero_obj.localized_name}",
            color=EMBED_COLOR_STATS,
        )
        description = (
            f"Запрос: `{truncate(situation, 200)}`\n"
            f"Распознано — {describe_item_context(recommendations.stages, recommendations.presets)}."
        )
        if recommendations.fallback_used:
            description += (
                "\n⚠️ Точных совпадений по пресетам ситуации не нашлось — "
                "показаны самые популярные предметы героя."
            )
        embed.description = description
        item_lines = [
            f"`{index}.` **{item.name}** — {format_percent(item.share)}"
            for index, item in enumerate(recommendations.items, start=1)
        ]
        stage_labels = ", ".join(
            ITEM_STAGE_LABELS.get(stage, stage) for stage in recommendations.stages
        )
        embed.add_field(
            name=truncate(f"Рекомендации · {stage_labels}", 256),
            value=truncate("\n".join(item_lines), EMBED_FIELD_VALUE_LIMIT),
            inline=False,
        )
        embed.set_footer(text="OpenDota itemPopularity · доля среди топ-кандидатов · данные кэшируются")
        await interaction.followup.send(embed=embed)

    # ------------------------------------------------------------------
    # /timers
    # ------------------------------------------------------------------

    @staticmethod
    def _static_timers_embed() -> discord.Embed:
        embed = discord.Embed(
            title=TIMER_SHOW_TITLE,
            color=EMBED_COLOR_TIMERS,
            description=(
                "Справочник таймеров Dota 2 (актуально для 2026 года) и текстовые напоминания. "
                "Бот не читает память и ввод игры — это не GSI-оверлей."
            ),
        )
        for section_name, lines in TIMER_SCHEDULE_SECTIONS:
            embed.add_field(
                name=section_name,
                value=truncate("\n".join(lines), EMBED_FIELD_VALUE_LIMIT),
                inline=False,
            )
        embed.add_field(
            name="Как включить напоминания",
            value=(
                "`/timers subscribe [channel]` — подписать канал (или ЛС).\n"
                "`/timers start [channel]` — запустить таймер: первое напоминание "
                "придёт в 1:45 игры (за 15 секунд до рун на 2:00), далее каждые 2 минуты.\n"
                "`/timers stop [channel]` — остановить (запустивший или администратор)."
            ),
            inline=False,
        )
        embed.set_footer(text=truncate(TIMER_SHOW_FOOTER, 2048))
        return embed

    @timers.command(name="show", description="Показать расписание таймеров рун, нейтралов и Рошана")
    async def timers_show(self, interaction: discord.Interaction) -> None:
        embed = self._static_timers_embed()
        channel = interaction.channel
        if channel is not None and hasattr(channel, "id"):
            record = await self.bot.timers.get(int(channel.id))
            if record is not None and record.active and record.next_reminder_at is not None:
                next_text = format_discord_timestamp(record.next_reminder_at, "R")
                embed.add_field(
                    name="Таймер в этом канале",
                    value=f"✅ Активен · следующее напоминание {next_text}",
                    inline=False,
                )
            else:
                embed.add_field(name="Таймер в этом канале", value="Не запущен", inline=False)
        await interaction.response.send_message(embed=embed)

    @timers.command(name="subscribe", description="Подписать канал (или ЛС) на напоминания о рунах")
    @app_commands.describe(channel="Текстовый канал сервера; без параметра — текущий канал или ЛС")
    async def timers_subscribe(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ) -> None:
        channel_id, guild_id, target = await self._resolve_timer_channel(interaction, channel)
        await self.bot.timers.subscribe(
            channel_id=channel_id,
            guild_id=guild_id,
            user_id=interaction.user.id,
        )
        mention = getattr(target, "mention", f"`{channel_id}`")
        await interaction.response.send_message(
            embed=success_embed(
                "Канал подписан",
                f"Напоминания о рунах будут приходить в {mention}. "
                "Запустите таймер командой `/timers start` в этом же канале "
                "или укажите канал в параметре `channel`.",
            ),
            ephemeral=True,
        )

    @timers.command(name="start", description="Запустить таймер рун: напоминания каждые 2 минуты")
    @app_commands.describe(channel="Текстовый канал сервера; без параметра — текущий канал или ЛС")
    async def timers_start(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ) -> None:
        channel_id, guild_id, target = await self._resolve_timer_channel(interaction, channel)
        existing = await self.bot.timers.get(channel_id)
        if (
            existing is not None
            and existing.active
            and not self._can_control_timer(interaction, existing.started_by)
        ):
            raise UserError(
                f"Таймер в этом канале уже запущен <@{existing.started_by}>. "
                "Перезапустить его может только он или администратор."
            )
        now = datetime.now(timezone.utc)
        first_reminder = now + timedelta(seconds=TIMER_FIRST_DELAY_SECONDS)
        await self.bot.timers.start(
            channel_id=channel_id,
            guild_id=guild_id,
            user_id=interaction.user.id,
            started_at=now,
            next_reminder_at=first_reminder,
            now=now,
        )
        mention = getattr(target, "mention", f"`{channel_id}`")
        embed = success_embed(
            "Таймер рун запущен",
            f"Канал: {mention}\n"
            f"Якорь старта: {format_discord_timestamp(now, 't')}.\n"
            f"Первое напоминание: {format_discord_timestamp(first_reminder, 'R')} — "
            "за 15 секунд до рун на 2:00 (Water Rune).\n"
            "Далее — каждые 2 минуты; при пропуске более 90 секунд тик пропускается без спама.",
        )
        embed.set_footer(text="Текстовые напоминания не читают игру: это не GSI-оверлей.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @timers.command(name="stop", description="Остановить напоминания о рунах в канале")
    @app_commands.describe(channel="Текстовый канал сервера; без параметра — текущий канал или ЛС")
    async def timers_stop(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ) -> None:
        channel_id, _guild_id, _target = await self._resolve_timer_channel(interaction, channel)
        existing = await self.bot.timers.get(channel_id)
        if existing is None or not existing.active:
            raise UserError("Таймер в этом канале не запущен.")
        if not self._can_control_timer(interaction, existing.started_by):
            raise UserError(
                "Остановить таймер может только тот, кто его запустил, или администратор."
            )
        stopped = await self.bot.timers.stop(channel_id)
        if not stopped:
            raise UserError("Таймер уже остановлен.")
        await interaction.response.send_message(
            embed=success_embed("Таймер остановлен", "Напоминания о рунах в этом канале отключены."),
            ephemeral=True,
        )


__all__ = ["AssistantCog"]
