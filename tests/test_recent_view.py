"""Тесты кнопок под /stats recent."""

from __future__ import annotations

from types import SimpleNamespace

import discord

from bot.recent_view import RecentMatchesView
from config import RECENT_MATCHES_PER_EMBED
from models.opendota import PlayerMatch


def _pm(index: int, *, hero_id: int = 1, win: bool = True) -> PlayerMatch:
    return PlayerMatch(
        match_id=9000000000 + index,
        hero_id=hero_id,
        player_slot=0 if win else 128,
        radiant_win=win,
        win=win,
        duration=1800,
        kills=10,
        deaths=2,
        assists=7,
        start_time=1793463494 + index * 3600,
    )


def _view(matches: list[PlayerMatch], hero_names=None):
    chunks = [
        matches[index : index + RECENT_MATCHES_PER_EMBED]
        for index in range(0, len(matches), RECENT_MATCHES_PER_EMBED)
    ]
    pages = [discord.Embed(title=f"page {i + 1}") for i in range(len(chunks))]

    async def loader(match_id: int) -> bytes:
        return b"png"

    return RecentMatchesView(
        pages=pages,
        match_chunks=chunks,
        owner_id=111,
        hero_names=hero_names or {1: "Axe", 2: "Lina"},
        load_image=loader,
    )


def test_recent_view_buttons_for_each_match_and_page() -> None:
    view = _view([_pm(i) for i in range(20)])
    match_buttons = [c for c in view.children if isinstance(c, discord.ui.Button) and c.label and c.label.startswith("#")]
    assert len(match_buttons) == 10
    assert [b.label for b in match_buttons[:2]] == ["#1 Axe", "#2 Axe"]
    assert {b.row for b in match_buttons} == {0, 1}
    nav = [c for c in view.children if isinstance(c, discord.ui.Button) and not (c.label or "").startswith("#")]
    assert [b.label for b in nav] == ["◀ Назад", "1/2", "Вперёд ▶"]
    assert nav[0].disabled is True and nav[2].disabled is False

    view.page = 1
    view._rebuild()  # noqa: SLF001
    labels = [
        c.label
        for c in view.children
        if isinstance(c, discord.ui.Button) and c.label and c.label.startswith("#")
    ]
    assert labels[0] == "#11 Axe" and labels[-1] == "#20 Axe"
    nav = [c for c in view.children if isinstance(c, discord.ui.Button) and not (c.label or "").startswith("#")]
    assert nav[0].disabled is False and nav[2].disabled is True


def test_recent_view_fewer_matches_fewer_buttons() -> None:
    view = _view([_pm(i) for i in range(5)])
    match_buttons = [c for c in view.children if isinstance(c, discord.ui.Button)]
    assert len(match_buttons) == 5
    assert all(b.row == 0 for b in match_buttons)
    assert [b.label for b in match_buttons] == [
        "#1 Axe",
        "#2 Axe",
        "#3 Axe",
        "#4 Axe",
        "#5 Axe",
    ]


async def test_recent_view_owner_check() -> None:
    view = _view([_pm(0)])

    class FakeResponse:
        def __init__(self) -> None:
            self.sent: list[dict] = []

        async def send_message(self, content=None, **kwargs) -> None:
            self.sent.append({"content": content, **kwargs})

    other = SimpleNamespace(user=SimpleNamespace(id=222), response=FakeResponse())
    assert await view.interaction_check(other) is False  # type: ignore[arg-type]
    assert len(other.response.sent) == 1
    assert other.response.sent[0]["ephemeral"] is True

    owner = SimpleNamespace(user=SimpleNamespace(id=111), response=FakeResponse())
    assert await view.interaction_check(owner) is True  # type: ignore[arg-type]


async def test_recent_view_sends_png_on_click() -> None:
    view = _view([_pm(0)])

    class FakeResponse:
        def __init__(self) -> None:
            self.deferred = False

        async def defer(self) -> None:
            self.deferred = True

    class FakeFollowup:
        def __init__(self) -> None:
            self.sent: list[dict] = []

        async def send(self, **kwargs) -> None:
            self.sent.append(kwargs)

    interaction = SimpleNamespace(response=FakeResponse(), followup=FakeFollowup())
    await view.open_match(interaction, _pm(0))  # type: ignore[arg-type]
    assert interaction.response.deferred is True
    assert len(interaction.followup.sent) == 1
    sent_file = interaction.followup.sent[0]["file"]
    assert sent_file.filename == "match_9000000000.png"
