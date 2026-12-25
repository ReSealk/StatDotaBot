"""Cog статистики OpenDota и регистрации Steam-аккаунтов."""

from __future__ import annotations

import asyncio
import io
import logging
import re
import sqlite3
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from config import (
    DEFAULT_RECENT_MATCHES,
    EMBED_COLOR_STATS,
    MAX_RECENT_MATCHES,
    RECENT_MATCHES_PER_EMBED,
    TOP_HEROES_LIMIT,
)
from bot.match_image import render_match_image
from bot.match_report import build_match_pages, build_recent_matches_pages
from bot.pagination import PaginatorView
from bot.recent_view import RecentMatchesView
from models.opendota import PlayerProfile
from services.analytics import (
    PlayerStats,
    compute_player_stats,
    summarize_hero_stats,
)
from services.steam import parse_steam_numeric_id
from utils.embeds import dota_embed, success_embed
from utils.errors import ExternalAPIError, NotFoundError, UserError
from utils.text import (
    format_percent,
    format_rank_tier,
)

if TYPE_CHECKING:
    from bot.main import DotaBot

logger = logging.getLogger(__name__)

_MENTION_RE = re.compile(r"^<@!?(\d+)>$")
_OPENDOTA_MATCH_URL = "https://www.opendota.com/matches/{match_id}"
_OPENDOTA_PLAYER_URL = "https://www.opendota.com/players/{account_id}"


class StatsCog(commands.Cog):
    """`/register` и группа `/stats` (player, hero, match, compare)."""

    stats = app_commands.Group(name="stats", description="Статистика Dota 2 (OpenDota)")

    def __init__(self, bot: "DotaBot") -> None:
        super().__init__()
        self.bot = bot

    # ------------------------------------------------------------------
    # Регистрация Steam
    # ------------------------------------------------------------------

    @app_commands.command(
        name="register",
        description="Привязать Steam-аккаунт (SteamID64, account_id или vanity) к вашему Discord",
    )
    @app_commands.describe(
        steam_id_or_vanity=(
            "SteamID64 (17 цифр), account_id, vanity из steamcommunity.com/id/... "
            "или ссылка на профиль Steam"
        )
    )
    async def register(self, interaction: discord.Interaction, steam_id_or_vanity: str) -> None:
        await interaction.response.defer(ephemeral=True)
        guild_id = interaction.guild_id or 0
        resolved = await self.bot.steam.resolve_identifier(steam_id_or_vanity)
        try:
            registration = await self.bot.registrations.upsert(
                guild_id=guild_id,
                discord_user_id=interaction.user.id,
                steam_account_id=resolved.account_id,
                persona_name=resolved.persona_name,
                steam_id64=resolved.steam_id64,
            )
        except sqlite3.IntegrityError as exc:
            other = await self.bot.registrations.get_by_steam(guild_id, resolved.account_id)
            if other is not None and other.discord_user_id != interaction.user.id:
                raise UserError(
                    f"Steam-аккаунт `{resolved.account_id}` уже привязан к <@{other.discord_user_id}> "
                    "на этом сервере."
                ) from exc
            raise UserError("Не удалось сохранить привязку: Steam-аккаунт уже используется.") from exc

        embed = success_embed(
            "Steam привязан",
            f"Аккаунт **{registration.persona_name}** сохранён для <@{interaction.user.id}>.",
        )
        embed.add_field(name="SteamID64", value=f"`{registration.steam_id64 or '—'}`", inline=True)
        embed.add_field(name="Account ID", value=f"`{registration.steam_account_id}`", inline=True)
        embed.add_field(
            name="Ранг",
            value=format_rank_tier(resolved.rank_tier) if resolved.rank_tier else "неизвестен",
            inline=True,
        )
        if resolved.avatar_url:
            embed.set_thumbnail(url=resolved.avatar_url)
        if resolved.profile_url:
            embed.add_field(name="Профиль", value=f"[Steam]({resolved.profile_url})", inline=False)
        embed.set_footer(
            text=(
                "Привязка действует на этом сервере. Перепривязать можно командой /register."
                if guild_id
                else "Личная привязка (ЛС)."
            )
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ------------------------------------------------------------------
    # Вспомогательные методы
    # ------------------------------------------------------------------

    async def _lookup_registration(self, guild_id: int, user: discord.abc.User) -> int:
        registration = await self.bot.registrations.get_by_discord(guild_id, user.id)
        if registration is None:
            raise UserError(
                f"Пользователь {user.mention} не зарегистрирован. "
                "Попросите его выполнить `/register <steam_id_or_vanity>`."
            )
        return registration.steam_account_id

    async def _resolve_target(
        self,
        interaction: discord.Interaction,
        steam_id: str | None,
        user: discord.User | None,
    ) -> int:
        guild_id = interaction.guild_id or 0
        if user is not None and steam_id:
            raise UserError("Укажите что-то одно: `steam_id` или `user`.")
        if user is None and not steam_id:
            raise UserError(
                "Укажите Steam ID / account_id в `steam_id` или выберите `user` "
                "(зарегистрированного через `/register`)."
            )
        if user is not None:
            return await self._lookup_registration(guild_id, user)

        raw = (steam_id or "").strip()
        mention_match = _MENTION_RE.match(raw)
        if mention_match:
            discord_id = int(mention_match.group(1))
            registration = await self.bot.registrations.get_by_discord(guild_id, discord_id)
            if registration is None:
                raise UserError(
                    f"Пользователь <@{discord_id}> не зарегистрирован. "
                    "Попросите его выполнить `/register <steam_id_or_vanity>`."
                )
            return registration.steam_account_id
        if not raw.isdigit():
            raise UserError(
                "Не понимаю Steam ID. Укажите SteamID64 (17 цифр), account_id (до 10 цифр) "
                "или `@упоминание` зарегистрированного пользователя."
            )
        if len(raw) >= 17:
            # Сначала пробуем как Discord ID зарегистрированного пользователя.
            registration = await self.bot.registrations.get_by_discord(guild_id, int(raw))
            if registration is not None:
                return registration.steam_account_id
        try:
            account_id, _steam_id64 = parse_steam_numeric_id(raw)
        except UserError as exc:
            raise UserError(
                "Не удалось распознать Steam ID. Поддерживаются SteamID64 (17 цифр) "
                "и account_id (до 10 цифр)."
            ) from exc
        return account_id

    async def _hero_names(self) -> dict[int, str]:
        try:
            heroes = await self.bot.catalog.by_id()
            return {hero_id: hero.localized_name for hero_id, hero in heroes.items()}
        except ExternalAPIError:
            logger.warning("Не удалось получить справочник героев для подписей", exc_info=True)
            return {}

    @staticmethod
    def _hero_name(names: dict[int, str], hero_id: int) -> str:
        return names.get(hero_id, f"Герой #{hero_id}")

    async def _item_names(self) -> dict[int, str]:
        try:
            items = await self.bot.opendota.get_items()
            return {item_id: item.display_name for item_id, item in items.items()}
        except ExternalAPIError:
            logger.warning("Не удалось получить справочник предметов", exc_info=True)
            return {}

    async def _send_pages(
        self,
        interaction: discord.Interaction,
        pages: list[discord.Embed],
    ) -> None:
        if len(pages) == 1:
            await interaction.followup.send(embed=pages[0])
            return
        view = PaginatorView(pages, owner_id=interaction.user.id)
        message = await interaction.followup.send(embed=pages[0], view=view)
        view.message = message

    async def _render_match_png(self, match_id: int) -> bytes:
        """Загружает матч из OpenDota и рисует PNG-карточку (в отдельном потоке)."""
        match = await self.bot.opendota.get_match(match_id)
        hero_names = await self._hero_names()
        item_names = await self._item_names()
        return await asyncio.to_thread(render_match_image, match, hero_names, item_names)

    def _player_embed(
        self,
        profile: PlayerProfile,
        account_id: int,
        stats: PlayerStats,
        hero_names: dict[int, str],
    ) -> discord.Embed:
        persona = profile.profile.personaname if profile.profile else f"Player {account_id}"
        profile_url = (
            profile.profile.profileurl
            if profile.profile and profile.profile.profileurl
            else _OPENDOTA_PLAYER_URL.format(account_id=account_id)
        )
        embed = discord.Embed(
            title=f"📊 {persona}",
            color=EMBED_COLOR_STATS,
            url=profile_url,
        )
        if profile.profile and profile.profile.avatarfull:
            embed.set_thumbnail(url=profile.profile.avatarfull)
        rank = format_rank_tier(profile.rank_tier)
        embed.description = f"Account ID: `{account_id}` · Ранг: **{rank}**"
        if stats.matches_played == 0:
            embed.add_field(
                name="Последние матчи",
                value="Матчей не найдено: профиль может быть скрыт или матчи ещё не проиндексированы.",
                inline=False,
            )
            return embed

        embed.add_field(
            name=f"Последние матчи ({stats.matches_played})",
            value=(
                f"**{stats.wins}W – {stats.losses}L**\n"
                f"Винрейт: **{format_percent(stats.win_rate)}**"
            ),
            inline=True,
        )
        embed.add_field(
            name="KDA",
            value=(
                f"**{stats.kda:.2f}**\n"
                f"В среднем: {stats.avg_kills:.1f} / {stats.avg_deaths:.1f} / {stats.avg_assists:.1f}"
            ),
            inline=True,
        )
        if stats.top_heroes:
            lines = [
                f"• {self._hero_name(hero_names, usage.hero_id)} — "
                f"{usage.games} игр, {format_percent(usage.win_rate)}"
                for usage in stats.top_heroes[:TOP_HEROES_LIMIT]
            ]
            embed.add_field(name="Топ героев", value="\n".join(lines), inline=False)
        embed.set_footer(text="OpenDota · данные кэшируются минимум на 5 минут")
        return embed

    @staticmethod
    def _player_stats_lines(label: str, stats: PlayerStats) -> str:
        if stats.matches_played == 0:
            return f"{label}: нет недавних матчей"
        return (
            f"{label}: **{stats.wins}W–{stats.losses}L** ({format_percent(stats.win_rate)}) · "
            f"KDA **{stats.kda:.2f}** ({stats.avg_kills:.1f}/{stats.avg_deaths:.1f}/{stats.avg_assists:.1f})"
        )

    # ------------------------------------------------------------------
    # /stats player
    # ------------------------------------------------------------------

    @stats.command(name="player", description="Статистика игрока по последним матчам")
    @app_commands.describe(
        steam_id="SteamID64 или account_id (например, 76561198047011640 или 86745912)",
        user="Упоминание зарегистрированного пользователя Discord",
        matches=f"Сколько последних матчей учесть (1–{MAX_RECENT_MATCHES})",
    )
    async def stats_player(
        self,
        interaction: discord.Interaction,
        steam_id: str | None = None,
        user: discord.User | None = None,
        matches: app_commands.Range[int, 1, MAX_RECENT_MATCHES] = DEFAULT_RECENT_MATCHES,
    ) -> None:
        account_id = await self._resolve_target(interaction, steam_id, user)
        await interaction.response.defer()
        try:
            profile, match_list = await asyncio.gather(
                self.bot.opendota.get_player(account_id),
                self.bot.opendota.get_player_matches(account_id, int(matches)),
            )
        except NotFoundError as exc:
            raise UserError(
                f"Игрок `{account_id}` не найден в OpenDota: профиль Dota 2 скрыт "
                "или ещё не проиндексирован. Привязка через `/register` при этом сохранена."
            ) from exc
        stats = compute_player_stats(account_id, match_list)
        hero_names = await self._hero_names()
        embed = self._player_embed(profile, account_id, stats, hero_names)
        await interaction.followup.send(embed=embed)

    # ------------------------------------------------------------------
    # /stats hero
    # ------------------------------------------------------------------

    @stats.command(name="hero", description="Статистика героя: винрейт, матчапы и длительности")
    @app_commands.describe(hero_name="Имя героя или алиас (например, Axe, Queen of Pain, AM)")
    async def stats_hero(self, interaction: discord.Interaction, hero_name: str) -> None:
        await interaction.response.defer()
        hero = await self.bot.catalog.resolve(hero_name)
        matchups, durations = await asyncio.gather(
            self.bot.opendota.get_hero_matchups(hero.id),
            self.bot.opendota.get_hero_durations(hero.id),
        )
        summary = summarize_hero_stats(matchups, durations)
        hero_names = await self._hero_names()

        embed = discord.Embed(
            title=f"🦸 {hero.localized_name}",
            color=EMBED_COLOR_STATS,
            description=(
                f"Атрибут: **{hero.primary_attr}** · Тип атаки: **{hero.attack_type}**"
                + (f" · Роли: {', '.join(hero.roles)}" if hero.roles else "")
            ),
        )
        if summary.games:
            embed.add_field(
                name="Винрейт героя",
                value=f"**{format_percent(summary.win_rate)}**\n{summary.games} матчей",
                inline=True,
            )
        else:
            embed.add_field(name="Винрейт героя", value="Нет данных", inline=True)

        if summary.best_matchups:
            best_lines = [
                f"• {self._hero_name(hero_names, item.hero_id)} — "
                f"**{format_percent(item.win_rate)}** ({item.games_played} игр)"
                for item in summary.best_matchups
            ]
            embed.add_field(name="Лучшие матчапы", value="\n".join(best_lines), inline=False)
        else:
            embed.add_field(name="Лучшие матчапы", value="Недостаточно данных", inline=False)

        if summary.worst_matchups:
            worst_lines = [
                f"• {self._hero_name(hero_names, item.hero_id)} — "
                f"**{format_percent(item.win_rate)}** ({item.games_played} игр)"
                for item in summary.worst_matchups
            ]
            embed.add_field(name="Худшие матчапы", value="\n".join(worst_lines), inline=False)

        if summary.duration_buckets:
            duration_lines = [
                f"• {bucket.label}: **{format_percent(bucket.win_rate)}** ({bucket.games} игр)"
                for bucket in summary.duration_buckets
            ]
            embed.add_field(name="Винрейт по длительности", value="\n".join(duration_lines), inline=False)
        embed.set_footer(text="OpenDota · данные кэшируются минимум на 5 минут")
        await interaction.followup.send(embed=embed)

    # ------------------------------------------------------------------
    # /stats match
    # ------------------------------------------------------------------

    @stats.command(
        name="match",
        description="Подробные данные матча по ID: драфт, APM и статистика каждого игрока, драки, цели",
    )
    @app_commands.describe(match_id="ID матча из OpenDota / Dota 2 (например, 8123456789)")
    async def stats_match(self, interaction: discord.Interaction, match_id: int) -> None:
        if match_id <= 0:
            raise UserError("match_id должен быть положительным числом.")
        await interaction.response.defer()
        try:
            match = await self.bot.opendota.get_match(match_id)
        except NotFoundError as exc:
            raise UserError(f"Матч `{match_id}` не найден в OpenDota.") from exc
        hero_names = await self._hero_names()
        item_names = await self._item_names()
        pages = build_match_pages(match, hero_names, item_names)
        image_bytes = await asyncio.to_thread(render_match_image, match, hero_names, item_names)
        filename = f"match_{match.match_id}.png"
        # Картинка прикреплена к первому Embed и остаётся вложением сообщения,
        # пока листаешь текстовые страницы отчёта кнопками ◀/▶.
        pages[0].set_image(url=f"attachment://{filename}")
        file = discord.File(io.BytesIO(image_bytes), filename=filename)
        if len(pages) == 1:
            await interaction.followup.send(embed=pages[0], file=file)
            return
        view = PaginatorView(pages, owner_id=interaction.user.id)
        message = await interaction.followup.send(embed=pages[0], file=file, view=view)
        view.message = message

    # ------------------------------------------------------------------
    # /stats recent
    # ------------------------------------------------------------------

    @stats.command(
        name="recent",
        description="Последние 20 матчей зарегистрированного участника сервера и их данные",
    )
    @app_commands.describe(
        user="Участник сервера, зарегистрированный через /register (по умолчанию — вы)",
        matches=f"Сколько последних матчей показать (1–{MAX_RECENT_MATCHES})",
    )
    async def stats_recent(
        self,
        interaction: discord.Interaction,
        user: discord.User | None = None,
        matches: app_commands.Range[int, 1, MAX_RECENT_MATCHES] = MAX_RECENT_MATCHES,
    ) -> None:
        guild = interaction.guild
        if guild is None:
            raise UserError(
                "Команда доступна только на сервере, где участник зарегистрирован через `/register`."
            )
        target = user or interaction.user
        registration = await self.bot.registrations.get_by_discord(guild.id, target.id)
        if registration is None:
            raise UserError(
                f"Пользователь {target.mention} не зарегистрирован на этом сервере. "
                "Попросите его выполнить `/register <steam_id_or_vanity>`."
            )
        await interaction.response.defer()
        match_list = await self.bot.opendota.get_recent_matches(registration.steam_account_id)
        match_list = match_list[: int(matches)]
        hero_names = await self._hero_names()
        pages = build_recent_matches_pages(
            display_name=target.display_name,
            persona_name=registration.persona_name,
            account_id=registration.steam_account_id,
            matches=match_list,
            hero_names=hero_names,
        )
        if not match_list:
            await interaction.followup.send(embed=pages[0])
            return
        chunks = [
            match_list[index : index + RECENT_MATCHES_PER_EMBED]
            for index in range(0, len(match_list), RECENT_MATCHES_PER_EMBED)
        ]
        view = RecentMatchesView(
            pages=pages,
            match_chunks=chunks,
            owner_id=interaction.user.id,
            hero_names=hero_names,
            load_image=self._render_match_png,
        )
        message = await interaction.followup.send(embed=pages[0], view=view)
        view.message = message

    # ------------------------------------------------------------------
    # /stats compare
    # ------------------------------------------------------------------

    @stats.command(name="compare", description="Сравнить двух зарегистрированных игроков")
    @app_commands.describe(
        user1="Первый пользователь Discord (зарегистрированный)",
        user2="Второй пользователь Discord (зарегистрированный)",
        matches=f"Сколько последних матчей учесть у каждого (1–{MAX_RECENT_MATCHES})",
    )
    async def stats_compare(
        self,
        interaction: discord.Interaction,
        user1: discord.User,
        user2: discord.User,
        matches: app_commands.Range[int, 1, MAX_RECENT_MATCHES] = DEFAULT_RECENT_MATCHES,
    ) -> None:
        guild_id = interaction.guild_id
        if guild_id is None:
            raise UserError("Сравнение доступно только на сервере, где игроки зарегистрированы.")
        if user1.id == user2.id:
            raise UserError("Выберите двух разных пользователей.")
        account1 = await self._lookup_registration(guild_id, user1)
        account2 = await self._lookup_registration(guild_id, user2)
        await interaction.response.defer()
        match_lists = await asyncio.gather(
            self.bot.opendota.get_player_matches(account1, int(matches)),
            self.bot.opendota.get_player_matches(account2, int(matches)),
        )
        stats1 = compute_player_stats(account1, match_lists[0])
        stats2 = compute_player_stats(account2, match_lists[1])

        embed = dota_embed("📊 Сравнение игроков")
        embed.add_field(
            name=user1.display_name,
            value=self._player_stats_lines("Матчи", stats1),
            inline=False,
        )
        embed.add_field(
            name=user2.display_name,
            value=self._player_stats_lines("Матчи", stats2),
            inline=False,
        )
        verdict_lines: list[str] = []
        if stats1.matches_played and stats2.matches_played:
            if stats1.win_rate > stats2.win_rate:
                verdict_lines.append(
                    f"• По винрейту впереди **{user1.display_name}** "
                    f"(+{stats1.win_rate - stats2.win_rate:.1f} п.п.)"
                )
            elif stats2.win_rate > stats1.win_rate:
                verdict_lines.append(
                    f"• По винрейту впереди **{user2.display_name}** "
                    f"(+{stats2.win_rate - stats1.win_rate:.1f} п.п.)"
                )
            else:
                verdict_lines.append("• Винрейт одинаковый")
            if stats1.kda > stats2.kda:
                verdict_lines.append(
                    f"• По KDA впереди **{user1.display_name}** (+{stats1.kda - stats2.kda:.2f})"
                )
            elif stats2.kda > stats1.kda:
                verdict_lines.append(
                    f"• По KDA впереди **{user2.display_name}** (+{stats2.kda - stats1.kda:.2f})"
                )
            else:
                verdict_lines.append("• KDA одинаковый")
        else:
            verdict_lines.append("• Недостаточно матчей для сравнения у одного из игроков")
        embed.add_field(name="Итог", value="\n".join(verdict_lines), inline=False)
        embed.set_footer(text=f"OpenDota · последние {matches} матчей у каждого · кэш ≥ 5 минут")
        await interaction.followup.send(embed=embed)
