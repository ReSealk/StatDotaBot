"""Кнопки под списком последних матчей: открытие PNG-карточки матча."""

from __future__ import annotations

import io
import logging
from typing import Awaitable, Callable, Mapping, Sequence

import discord

from config import RECENT_MATCHES_PER_EMBED
from models.opendota import PlayerMatch
from utils.errors import ExternalAPIError, NotFoundError
from utils.text import truncate

logger = logging.getLogger(__name__)

MatchImageLoader = Callable[[int], Awaitable[bytes]]


class _MatchButton(discord.ui.Button):
    def __init__(
        self,
        view: "RecentMatchesView",
        *,
        match: PlayerMatch,
        index: int,
        label: str,
        row: int,
    ) -> None:
        super().__init__(
            label=label,
            style=discord.ButtonStyle.success if match.is_win else discord.ButtonStyle.danger,
            row=row,
        )
        self.match = match
        self.index = index
        self._owner_view = view

    async def callback(self, interaction: discord.Interaction) -> None:
        await self._owner_view.open_match(interaction, self.match)


class _NavButton(discord.ui.Button):
    def __init__(
        self,
        view: "RecentMatchesView",
        *,
        label: str,
        style: discord.ButtonStyle,
        row: int,
        delta: int | None,
        disabled: bool = False,
    ) -> None:
        super().__init__(label=label, style=style, row=row, disabled=disabled)
        self._owner_view = view
        self._delta = delta

    async def callback(self, interaction: discord.Interaction) -> None:
        if self._delta is None:
            await interaction.response.defer()
            return
        await self._owner_view.change_page(interaction, self._delta)


class RecentMatchesView(discord.ui.View):
    """Список матчей с кнопками под каждый матч и пагинацией страниц.

    На странице не больше 10 матчей — значит, и кнопок матчей не больше 10
    (5 в ряд). Если запрошено меньше матчей, кнопок тоже меньше.
    """

    def __init__(
        self,
        *,
        pages: Sequence[discord.Embed],
        match_chunks: Sequence[Sequence[PlayerMatch]],
        owner_id: int,
        hero_names: Mapping[int, str],
        load_image: MatchImageLoader,
        timeout: float = 600.0,
    ) -> None:
        super().__init__(timeout=timeout)
        if not pages:
            raise ValueError("RecentMatchesView требует хотя бы одну страницу")
        if len(pages) != len(match_chunks):
            raise ValueError("Количество страниц и списков матчей должно совпадать")
        self.pages = list(pages)
        self.match_chunks = [list(chunk) for chunk in match_chunks]
        self.owner_id = owner_id
        self.hero_names = dict(hero_names)
        self.load_image = load_image
        self.page = 0
        self.message: discord.Message | discord.WebhookMessage | None = None
        self._busy_matches: set[int] = set()
        self._rebuild()

    # ------------------------------------------------------------------
    # Компоновка кнопок
    # ------------------------------------------------------------------

    def _rebuild(self) -> None:
        self.clear_items()
        chunk = self.match_chunks[self.page] if self.page < len(self.match_chunks) else []
        offset = self.page * RECENT_MATCHES_PER_EMBED

        for local_index, match in enumerate(chunk[:RECENT_MATCHES_PER_EMBED]):
            global_index = offset + local_index + 1
            hero = self.hero_names.get(match.hero_id, f"Герой #{match.hero_id}")
            label = truncate(f"#{global_index} {hero}", 80)
            self.add_item(
                _MatchButton(
                    self,
                    match=match,
                    index=global_index,
                    label=label,
                    row=local_index // 5,
                )
            )

        if len(self.pages) > 1:
            nav_row = 2
            self.add_item(
                _NavButton(
                    self,
                    label="◀ Назад",
                    style=discord.ButtonStyle.secondary,
                    row=nav_row,
                    delta=-1,
                    disabled=self.page <= 0,
                )
            )
            self.add_item(
                _NavButton(
                    self,
                    label=f"{self.page + 1}/{len(self.pages)}",
                    style=discord.ButtonStyle.secondary,
                    row=nav_row,
                    delta=None,
                    disabled=True,
                )
            )
            self.add_item(
                _NavButton(
                    self,
                    label="Вперёд ▶",
                    style=discord.ButtonStyle.primary,
                    row=nav_row,
                    delta=1,
                    disabled=self.page >= len(self.pages) - 1,
                )
            )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Это меню открыто другим пользователем. Запустите `/stats recent` самостоятельно.",
                ephemeral=True,
            )
            return False
        return True

    async def change_page(self, interaction: discord.Interaction, delta: int) -> None:
        self.page = max(0, min(len(self.pages) - 1, self.page + delta))
        self._rebuild()
        await interaction.response.edit_message(embed=self.pages[self.page], view=self)

    # ------------------------------------------------------------------
    # Открытие PNG по кнопке
    # ------------------------------------------------------------------

    async def open_match(self, interaction: discord.Interaction, match: PlayerMatch) -> None:
        match_id = match.match_id
        if match_id in self._busy_matches:
            await interaction.response.send_message(
                "Картинка по этому матчу уже генерируется, подождите…",
                ephemeral=True,
            )
            return
        self._busy_matches.add(match_id)
        try:
            await interaction.response.defer()
            try:
                image_bytes = await self.load_image(match_id)
            except NotFoundError:
                await interaction.followup.send(
                    f"Матч `{match_id}` не найден в OpenDota.", ephemeral=True
                )
                return
            except ExternalAPIError as exc:
                message = exc.user_message or f"Сервис {exc.service} временно недоступен, попробуйте позже."
                await interaction.followup.send(message, ephemeral=True)
                return
            except Exception:
                logger.exception("Не удалось сгенерировать картинку матча %s", match_id)
                await interaction.followup.send(
                    "Не удалось сгенерировать картинку матча. Попробуйте ещё раз позже.",
                    ephemeral=True,
                )
                return
            file = discord.File(io.BytesIO(image_bytes), filename=f"match_{match_id}.png")
            await interaction.followup.send(file=file)
        finally:
            self._busy_matches.discard(match_id)

    async def on_timeout(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        if self.message is None:
            return
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            logger.debug("Не удалось обновить истёкшие кнопки матчей", exc_info=True)


__all__ = ["RecentMatchesView"]
