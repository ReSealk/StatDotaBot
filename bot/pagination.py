"""Кнопочная пагинация для длинных Embed-отчётов."""

from __future__ import annotations

import logging
from typing import Sequence

import discord

logger = logging.getLogger(__name__)


class PaginatorView(discord.ui.View):
    """Листалка страниц (◀ / счётчик / ▶) для одного пользователя."""

    def __init__(
        self,
        pages: Sequence[discord.Embed],
        *,
        owner_id: int,
        timeout: float = 300.0,
    ) -> None:
        super().__init__(timeout=timeout)
        if not pages:
            raise ValueError("PaginatorView требует хотя бы одну страницу")
        self.pages = list(pages)
        self.owner_id = owner_id
        self.page = 0
        self.message: discord.Message | discord.WebhookMessage | None = None
        self._refresh()

    def _refresh(self) -> None:
        self.previous_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= len(self.pages) - 1
        self.counter_button.label = f"{self.page + 1}/{len(self.pages)}"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Это меню открыто другим пользователем. Запустите команду самостоятельно.",
                ephemeral=True,
            )
            return False
        return True

    async def _change_page(self, interaction: discord.Interaction, delta: int) -> None:
        self.page = max(0, min(len(self.pages) - 1, self.page + delta))
        self._refresh()
        await interaction.response.edit_message(embed=self.pages[self.page], view=self)

    @discord.ui.button(label="◀ Назад", style=discord.ButtonStyle.secondary, row=0)
    async def previous_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self._change_page(interaction, -1)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True, row=0)
    async def counter_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()

    @discord.ui.button(label="Вперёд ▶", style=discord.ButtonStyle.primary, row=0)
    async def next_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await self._change_page(interaction, 1)

    async def on_timeout(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        if self.message is None:
            return
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            logger.debug("Не удалось обновить истёкшую пагинацию", exc_info=True)


__all__ = ["PaginatorView"]
