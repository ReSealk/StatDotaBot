"""Тесты генерации PNG-карточки матча."""

from __future__ import annotations

import io

from PIL import Image

from bot.match_image import WIDTH, render_match_image
from models.opendota import MatchDetail
from tests.test_match_report import HERO_NAMES, ITEM_NAMES, _match


def test_render_match_image_returns_png_with_all_players() -> None:
    data = render_match_image(_match(), HERO_NAMES, ITEM_NAMES)
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(data) > 10_000
    with Image.open(io.BytesIO(data)) as image:
        assert image.size[0] == WIDTH
        assert image.size[1] >= 1500
        assert image.mode == "RGB"


def test_render_match_image_minimal_match() -> None:
    data = render_match_image(MatchDetail(match_id=1, players=[]), {}, {})
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(io.BytesIO(data)) as image:
        assert image.size[0] == WIDTH


def test_render_match_image_handles_long_and_missing_names() -> None:
    match = _match()
    match.players[0].personaname = "Очень длинный ник " * 15
    match.players[0].actions_per_min = None
    match.players[0].hero_id = 999999
    match.players[0].item_0 = 999999
    data = render_match_image(match, HERO_NAMES, ITEM_NAMES)
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(io.BytesIO(data)) as image:
        assert image.size[0] == WIDTH
