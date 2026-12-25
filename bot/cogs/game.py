"""Cog сбора на игру: `/game ...`, кнопки и напоминания."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import (
    DEFAULT_GAME_MIN_PLAYERS,
    EMBED_COLOR_DOTA,
    EMBED_COLOR_ERROR,
    EMBED_COLOR_INFO,
    EMBED_COLOR_SUCCESS,
    GAME_BUTTON_CANCEL,
    GAME_BUTTON_JOIN,
    GAME_BUTTON_LEAVE,
    GAME_BUTTON_START,
    GAME_CUSTOM_ID_PREFIX,
    GAME_REMINDER_EARLY_SECONDS,
    GAME_REMINDER_LOOP_SECONDS,
    GAME_REMINDER_STALE_SECONDS,
    GAME_STATUS_LABELS,
    MAX_GAME_PLAYERS,
    MIN_GAME_PLAYERS,
    MSG_GENERIC_ERROR,
)
from models.game import Game, GameStatus
from utils.embeds import error_embed, info_embed, success_embed, warning_embed
from utils.errors import UserError
from utils.text import format_discord_timestamp
from utils.time_parser import TimeParseError, parse_time_spec

if TYPE_CHECKING:
    from bot.main import DotaBot

logger = logging.getLogger(__name__)

_BUTTON_JOIN_LABEL = "Записаться"
_BUTTON_LEAVE_LABEL = "Выйти"
_BUTTON_START_LABEL = "Старт"
_BUTTON_CANCEL_LABEL = "Отменить"
_GAME_CHANNEL_TYPES = (discord.TextChannel, discord.Thread)


def _allowed_mentions() -> discord.AllowedMentions:
    """Упоминаем только пользователей: без @everyone/@here и ролей."""
    return discord.AllowedMentions(users=True, roles=False, everyone=False, replied_user=False)


class GameView(discord.ui.View):
    """Persistent-кнопки одного сбора (`timeout=None`, custom_id с id сбора)."""

    def __init__(self, cog: "GameCog", game_id: int) -> None:
        super().__init__(timeout=None)
        self.cog = cog
        self.game_id = game_id
        self.add_item(self._button(_BUTTON_JOIN_LABEL, discord.ButtonStyle.success, "⚔️", GAME_BUTTON_JOIN, row=0))
        self.add_item(self._button(_BUTTON_LEAVE_LABEL, discord.ButtonStyle.secondary, "🚪", GAME_BUTTON_LEAVE, row=0))
        self.add_item(self._button(_BUTTON_START_LABEL, discord.ButtonStyle.primary, "▶️", GAME_BUTTON_START, row=1))
        self.add_item(self._button(_BUTTON_CANCEL_LABEL, discord.ButtonStyle.danger, "🛑", GAME_BUTTON_CANCEL, row=1))

    def _button(
        self,
        label: str,
        style: discord.ButtonStyle,
        emoji: str,
        action: str,
        *,
        row: int,
    ) -> discord.ui.Button:
        button = discord.ui.Button(
            label=label,
            style=style,
            emoji=emoji,
            custom_id=f"{GAME_CUSTOM_ID_PREFIX}:{action}:{self.game_id}",
            row=row,
        )
        button.callback = self._make_callback(action)
        return button

    def _make_callback(self, action: str):
        async def callback(interaction: discord.Interaction) -> None:
            await self.cog.dispatch_button(interaction, action, self.game_id)

        return callback


class GameCog(commands.Cog):
    """Сборы на игру: создание, запись кнопками, статус, напоминания."""

    game = app_commands.Group(name="game", description="Сбор на игру в Dota 2")

    def __init__(self, bot: "DotaBot") -> None:
        super().__init__()
        self.bot = bot

    # ------------------------------------------------------------------
    # Жизненный цикл
    # ------------------------------------------------------------------

    async def cog_load(self) -> None:
        for game in await self.bot.games.list_open():
            self.bot.add_view(GameView(self, game.id))
        self.game_reminder_loop.start()

    async def cog_unload(self) -> None:
        self.game_reminder_loop.cancel()

    @tasks.loop(seconds=GAME_REMINDER_LOOP_SECONDS)
    async def game_reminder_loop(self) -> None:
        """Единый цикл напоминаний по всем открытым сборам с временем."""
        try:
            await self._reminder_tick()
        except Exception:
            logger.exception("Ошибка в цикле напоминаний сборов")

    @game_reminder_loop.before_loop
    async def _before_reminder_loop(self) -> None:
        await self.bot.wait_until_ready()

    async def _reminder_tick(self) -> None:
        now = datetime.now(timezone.utc)
        for game in await self.bot.games.list_open():
            if game.scheduled_at is None or game.reminded_start:
                continue
            delta = (game.scheduled_at - now).total_seconds()
            if delta <= 0:
                if (now - game.scheduled_at).total_seconds() > GAME_REMINDER_STALE_SECONDS:
                    # Устаревший сбор: помечаем, но не спамим.
                    await self.bot.games.mark_reminder(game.id, "start")
                    continue
                if await self.bot.games.mark_reminder(game.id, "start"):
                    await self._send_reminder(game, kind="start")
            elif delta <= GAME_REMINDER_EARLY_SECONDS and not game.reminded_10m:
                if await self.bot.games.mark_reminder(game.id, "10m"):
                    await self._send_reminder(game, kind="10m")

    async def _send_reminder(self, game: Game, *, kind: str) -> None:
        channel = await self._get_channel(game.channel_id)
        if channel is None:
            logger.warning("Канал %s для напоминания о сборе #%s недоступен", game.channel_id, game.id)
            return
        participant_ids = await self.bot.games.list_participant_ids(game.id)
        count = len(participant_ids)
        mentions = self._mentions_text(participant_ids, game.host_id)
        prefix = f"{mentions} " if mentions else ""
        if kind == "start":
            missing = max(0, game.min_players - count)
            tail = f" Не хватает ещё {missing}." if missing else ""
            content = (
                f"🎮 {prefix}Сбор **{game.title}** начинается сейчас! "
                f"Участников: {count}/{game.min_players}.{tail}"
            )
        else:
            assert game.scheduled_at is not None
            when = f"{format_discord_timestamp(game.scheduled_at, 'R')} ({format_discord_timestamp(game.scheduled_at, 't')})"
            content = (
                f"🕙 {prefix}Напоминание: сбор **{game.title}** начнётся {when}. "
                f"Участников: {count}/{game.min_players}."
            )
        try:
            await channel.send(content=content, allowed_mentions=_allowed_mentions())
        except discord.HTTPException:
            logger.exception("Не удалось отправить напоминание о сборе #%s", game.id)

    # ------------------------------------------------------------------
    # Вспомогательные методы
    # ------------------------------------------------------------------

    @staticmethod
    def _require_game_channel(interaction: discord.Interaction) -> tuple[discord.TextChannel | discord.Thread, int]:
        channel = interaction.channel
        guild = interaction.guild
        if guild is None or not isinstance(channel, _GAME_CHANNEL_TYPES):
            raise UserError("Команда `/game` доступна только в текстовом канале сервера.")
        return channel, guild.id

    def _is_admin_member(self, interaction: discord.Interaction) -> bool:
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

    def _can_manage(self, interaction: discord.Interaction, game: Game) -> bool:
        return interaction.user.id == game.host_id or self._is_admin_member(interaction)

    @staticmethod
    def _mentions_text(participant_ids: list[int], host_id: int) -> str:
        ids = list(dict.fromkeys([*participant_ids, host_id]))
        return " ".join(f"<@{user_id}>" for user_id in ids)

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

    def _build_embed(self, game: Game, participant_ids: list[int]) -> discord.Embed:
        count = len(participant_ids)
        color = {
            GameStatus.OPEN: EMBED_COLOR_DOTA,
            GameStatus.STARTED: EMBED_COLOR_SUCCESS,
            GameStatus.CANCELLED: EMBED_COLOR_ERROR,
        }.get(game.status, EMBED_COLOR_INFO)
        embed = discord.Embed(title=f"🎮 {game.title} #{game.id}", color=color)
        embed.add_field(name="Хост", value=f"<@{game.host_id}>", inline=True)
        embed.add_field(
            name="Статус",
            value=GAME_STATUS_LABELS.get(game.status.value, game.status.value),
            inline=True,
        )
        if game.scheduled_at is not None:
            when = (
                f"{format_discord_timestamp(game.scheduled_at, 'F')} "
                f"({format_discord_timestamp(game.scheduled_at, 'R')})"
            )
        else:
            when = "По готовности (без времени)"
        embed.add_field(name="Когда", value=when, inline=False)
        if participant_ids:
            participants = "\n".join(f"• <@{user_id}>" for user_id in participant_ids)
        else:
            participants = "Пока никого"
        embed.add_field(
            name=f"Участники ({count}/{game.min_players})",
            value=participants[:1024],
            inline=False,
        )
        if game.status == GameStatus.OPEN:
            embed.set_footer(text="Запись — кнопками ниже. Старт и отмена — хост или администратор.")
        else:
            embed.set_footer(text=f"Сбор #{game.id}")
        return embed

    async def _refresh_game_message(self, game_id: int) -> None:
        """Обновляет карточку сбора; для открытого сбора оставляет кнопки."""
        game = await self.bot.games.get(game_id)
        if game is None or game.message_id is None:
            return
        channel = await self._get_channel(game.channel_id)
        if channel is None:
            return
        participant_ids = await self.bot.games.list_participant_ids(game.id)
        embed = self._build_embed(game, participant_ids)
        view: discord.ui.View | None = GameView(self, game.id) if game.status == GameStatus.OPEN else None
        try:
            message = await channel.fetch_message(game.message_id)
            await message.edit(embed=embed, view=view)
        except discord.HTTPException:
            logger.warning("Не удалось обновить сообщение сбора #%s", game.id, exc_info=True)

    async def _send_game_card(self, game: Game, channel: discord.TextChannel | discord.Thread) -> discord.Message:
        participant_ids = await self.bot.games.list_participant_ids(game.id)
        embed = self._build_embed(game, participant_ids)
        view = GameView(self, game.id)
        try:
            message = await channel.send(embed=embed, view=view, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as exc:
            await self.bot.games.delete(game.id)
            raise UserError("Не удалось отправить сообщение со сбором в этот канал (нет прав?).") from exc
        await self.bot.games.set_message_id(game.id, message.id)
        return message

    async def _create_game(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | discord.Thread,
        guild_id: int,
        *,
        scheduled_at: datetime | None,
    ) -> Game:
        try:
            game = await self.bot.games.create(
                guild_id=guild_id,
                channel_id=channel.id,
                host_id=interaction.user.id,
                min_players=DEFAULT_GAME_MIN_PLAYERS,
                scheduled_at=scheduled_at,
            )
        except sqlite3.IntegrityError as exc:
            raise UserError(
                "В этом канале уже есть открытый сбор. Используйте `/game status` или `/game cancel`."
            ) from exc
        await self.bot.games.add_participant(game.id, interaction.user.id)
        await self._send_game_card(game, channel)
        return game

    async def _announce_minimum_reached(self, game: Game, channel: discord.TextChannel | discord.Thread) -> None:
        participant_ids = await self.bot.games.list_participant_ids(game.id)
        count = len(participant_ids)
        mentions = self._mentions_text(participant_ids, game.host_id)
        content = (
            f"✅ {mentions} — минимум собран ({count}/{game.min_players})! "
            f"Сбор **{game.title}** готов к старту."
        )
        try:
            await channel.send(content=content, allowed_mentions=_allowed_mentions())
        except discord.HTTPException:
            logger.exception("Не удалось отправить уведомление о минимуме для сбора #%s", game.id)

    # ------------------------------------------------------------------
    # Слэш-команды
    # ------------------------------------------------------------------

    @game.command(name="start", description="Создать сбор на игру (минимум участников по умолчанию — 5)")
    async def game_start(self, interaction: discord.Interaction) -> None:
        channel, guild_id = self._require_game_channel(interaction)
        existing = await self.bot.games.get_open_for_channel(guild_id, channel.id)
        if existing is not None:
            raise UserError(
                f"В канале уже есть открытый сбор #{existing.id}. "
                "Посмотрите `/game status`, измените время через `/game at` или отмените `/game cancel`."
            )
        game = await self._create_game(interaction, channel, guild_id, scheduled_at=None)
        await interaction.response.send_message(
            embed=success_embed(
                "Сбор создан",
                f"Сбор #{game.id} открыт в этом канале. Вы добавлены как хост и участник; "
                f"минимум — {game.min_players} игроков.",
            ),
            ephemeral=True,
        )

    @game.command(name="at", description="Создать сбор на время или перенести время открытого сбора")
    @app_commands.describe(time="Время: `9pm`, `9:30pm`, `21:30`, `in 1h`, `in 30m`, `in 1h 30m`")
    async def game_at(self, interaction: discord.Interaction, time: str) -> None:
        channel, guild_id = self._require_game_channel(interaction)
        try:
            scheduled_at = parse_time_spec(time, tz=self.bot.settings.tzinfo)
        except TimeParseError as exc:
            raise UserError(str(exc)) from exc
        now = datetime.now(timezone.utc)
        if scheduled_at <= now:
            raise UserError("Время сбора должно быть в будущем.")

        existing = await self.bot.games.get_open_for_channel(guild_id, channel.id)
        if existing is not None:
            if not self._can_manage(interaction, existing):
                raise UserError("Перенести время сбора может только хост или администратор.")
            updated = await self.bot.games.set_scheduled_at(existing.id, scheduled_at)
            if not updated:
                raise UserError("Сбор уже завершён — создайте новый командой `/game at`.")
            await self._refresh_game_message(existing.id)
            await interaction.response.send_message(
                embed=success_embed(
                    "Время сбора изменено",
                    f"Сбор #{existing.id} начнётся {format_discord_timestamp(scheduled_at, 'F')} "
                    f"({format_discord_timestamp(scheduled_at, 'R')}). Напоминания сброшены.",
                ),
                ephemeral=True,
            )
            return

        game = await self._create_game(interaction, channel, guild_id, scheduled_at=scheduled_at)
        await interaction.response.send_message(
            embed=success_embed(
                "Сбор создан",
                f"Сбор #{game.id} назначен на {format_discord_timestamp(scheduled_at, 'F')} "
                f"({format_discord_timestamp(scheduled_at, 'R')}). "
                "Напомню за 10 минут и в момент старта.",
            ),
            ephemeral=True,
        )

    @game.command(name="if", description="Изменить минимальное число игроков для открытого сбора")
    @app_commands.describe(players=f"Минимум игроков ({MIN_GAME_PLAYERS}–{MAX_GAME_PLAYERS})")
    async def game_if(
        self,
        interaction: discord.Interaction,
        players: app_commands.Range[int, MIN_GAME_PLAYERS, MAX_GAME_PLAYERS],
    ) -> None:
        channel, guild_id = self._require_game_channel(interaction)
        game = await self.bot.games.get_open_for_channel(guild_id, channel.id)
        if game is None:
            raise UserError("В этом канале нет открытого сбора. Создайте его командой `/game start`.")
        if not self._can_manage(interaction, game):
            raise UserError("Менять минимум участников может только хост или администратор.")
        old_min = game.min_players
        new_min = int(players)
        participant_ids = await self.bot.games.list_participant_ids(game.id)
        count = len(participant_ids)
        before_reached = count >= old_min
        if new_min != old_min:
            updated = await self.bot.games.set_min_players(game.id, new_min)
            if not updated:
                raise UserError("Сбор уже завершён.")
            await self._refresh_game_message(game.id)
        after_reached = count >= new_min
        await interaction.response.send_message(
            embed=success_embed(
                "Минимум участников обновлён",
                f"Сбор #{game.id}: минимум {old_min} → {new_min}. Сейчас участников: {count}/{new_min}."
                + (" Минимум достигнут!" if after_reached else ""),
            ),
            ephemeral=True,
        )
        if after_reached and not before_reached:
            game = await self.bot.games.get(game.id)
            if game is not None:
                await self._announce_minimum_reached(game, channel)

    @game.command(name="status", description="Показать статус открытого сбора в этом канале")
    async def game_status(self, interaction: discord.Interaction) -> None:
        channel, guild_id = self._require_game_channel(interaction)
        game = await self.bot.games.get_open_for_channel(guild_id, channel.id)
        if game is None:
            await interaction.response.send_message(
                embed=info_embed("Сборы", "В этом канале нет открытого сбора. Создайте его: `/game start`."),
                ephemeral=True,
            )
            return
        participant_ids = await self.bot.games.list_participant_ids(game.id)
        await interaction.response.send_message(embed=self._build_embed(game, participant_ids))

    @game.command(name="cancel", description="Отменить открытый сбор в этом канале")
    async def game_cancel(self, interaction: discord.Interaction) -> None:
        channel, guild_id = self._require_game_channel(interaction)
        game = await self.bot.games.get_open_for_channel(guild_id, channel.id)
        if game is None:
            raise UserError("В этом канале нет открытого сбора.")
        if not self._can_manage(interaction, game):
            raise UserError("Отменить сбор может только хост или администратор.")
        changed = await self.bot.games.transition_status(game.id, GameStatus.CANCELLED)
        if not changed:
            raise UserError("Сбор уже завершён.")
        await self._refresh_game_message(game.id)
        await interaction.response.send_message(
            embed=success_embed("Сбор отменён", f"Сбор #{game.id} отменён."),
            ephemeral=True,
        )

    # ------------------------------------------------------------------
    # Кнопки
    # ------------------------------------------------------------------

    async def dispatch_button(self, interaction: discord.Interaction, action: str, game_id: int) -> None:
        """Точка входа кнопок с обработкой ошибок (у кнопок нет глобального error-handler)."""
        try:
            await self._handle_button(interaction, action, game_id)
        except UserError as exc:
            await self._respond_button(interaction, embed=error_embed(str(exc)))
        except Exception:
            logger.exception("Ошибка обработки кнопки %s для сбора #%s", action, game_id)
            await self._respond_button(interaction, embed=error_embed(MSG_GENERIC_ERROR))

    @staticmethod
    async def _respond_button(interaction: discord.Interaction, *, embed: discord.Embed) -> None:
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning("Не удалось ответить на нажатие кнопки", exc_info=True)

    async def _handle_button(self, interaction: discord.Interaction, action: str, game_id: int) -> None:
        game = await self.bot.games.get(game_id)
        if game is None:
            await interaction.response.send_message(
                embed=error_embed("Сбор не найден (возможно, удалён)."), ephemeral=True
            )
            return
        if not game.is_open:
            await self._refresh_game_message(game.id)
            await interaction.response.send_message(
                embed=info_embed(
                    "Сбор завершён",
                    f"Сбор #{game.id} уже в статусе «{GAME_STATUS_LABELS.get(game.status.value, game.status.value)}».",
                ),
                ephemeral=True,
            )
            return

        # Чтение action из custom_id: поддержаны значения из config (game:join и т.п.).
        if action == GAME_BUTTON_JOIN:
            await self._handle_join(interaction, game)
        elif action == GAME_BUTTON_LEAVE:
            await self._handle_leave(interaction, game)
        elif action == GAME_BUTTON_START:
            await self._handle_terminal(interaction, game, GameStatus.STARTED)
        elif action == GAME_BUTTON_CANCEL:
            await self._handle_terminal(interaction, game, GameStatus.CANCELLED)
        else:
            await interaction.response.send_message(
                embed=error_embed("Неизвестное действие кнопки."), ephemeral=True
            )

    async def _handle_join(self, interaction: discord.Interaction, game: Game) -> None:
        added = await self.bot.games.add_participant(game.id, interaction.user.id)
        if not added:
            fresh = await self.bot.games.get(game.id)
            if fresh is None or not fresh.is_open:
                await self._refresh_game_message(game.id)
                await interaction.response.send_message(
                    embed=info_embed("Сбор завершён", "Запись в этот сбор уже закрыта."), ephemeral=True
                )
            else:
                await interaction.response.send_message(
                    embed=info_embed("Вы уже записаны", f"Вы участвуете в сборе #{game.id}."), ephemeral=True
                )
            return
        participant_ids = await self.bot.games.list_participant_ids(game.id)
        count = len(participant_ids)
        await interaction.response.send_message(
            embed=success_embed("Вы записаны", f"Сбор #{game.id}: участников {count}/{game.min_players}."),
            ephemeral=True,
        )
        await self._refresh_game_message(game.id)
        channel = await self._get_channel(game.channel_id)
        if count == game.min_players and isinstance(channel, _GAME_CHANNEL_TYPES):
            await self._announce_minimum_reached(game, channel)

    async def _handle_leave(self, interaction: discord.Interaction, game: Game) -> None:
        if interaction.user.id == game.host_id:
            raise UserError("Хост не может выйти из своего сбора. Отмените сбор командой `/game cancel`.")
        removed = await self.bot.games.remove_participant(game.id, interaction.user.id)
        if not removed:
            raise UserError("Вы не были записаны в этот сбор.")
        participant_ids = await self.bot.games.list_participant_ids(game.id)
        await interaction.response.send_message(
            embed=success_embed(
                "Вы вышли из сбора",
                f"Сбор #{game.id}: участников {len(participant_ids)}/{game.min_players}.",
            ),
            ephemeral=True,
        )
        await self._refresh_game_message(game.id)

    async def _handle_terminal(
        self, interaction: discord.Interaction, game: Game, new_status: GameStatus
    ) -> None:
        if not self._can_manage(interaction, game):
            raise UserError("Старт и отмена сбора доступны только хосту или администратору.")
        changed = await self.bot.games.transition_status(game.id, new_status)
        if not changed:
            await self._refresh_game_message(game.id)
            raise UserError("Сбор уже завершён.")
        await self._refresh_game_message(game.id)
        if new_status == GameStatus.STARTED:
            participant_ids = await self.bot.games.list_participant_ids(game.id)
            embed = success_embed(
                "Сбор стартовал",
                f"Сбор #{game.id} запущен. Участников: {len(participant_ids)}/{game.min_players}. Удачи!",
            )
        else:
            embed = warning_embed("Сбор отменён", f"Сбор #{game.id} отменён хостом или администратором.")
        await interaction.response.send_message(embed=embed, ephemeral=True)
