"""Генерация PNG-карточки матча со статистикой всех игроков (Pillow)."""

from __future__ import annotations

import io
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Mapping, Sequence

from PIL import Image, ImageDraw, ImageFont

from bot.match_report import (
    _ability_build,
    _damage_taken_total,
    _f,
    _fmt,
    _format_multikills,
    _format_runes,
    _hero_name,
    _label,
    _n,
    _neutral_history,
    _player_backpack,
    _player_items,
    _player_name,
    _player_neutral_items,
)
from config import (
    DOTA_SIDE_DIRE,
    DOTA_SIDE_RADIANT,
    GAME_MODE_LABELS,
    LANE_ROLE_LABELS,
    LOBBY_TYPE_LABELS,
    REGION_LABELS,
)
from models.opendota import MatchDetail, MatchPlayer
from utils.text import format_duration, format_rank_tier

# ---------------------------------------------------------------------------
# Размеры и цвета
# ---------------------------------------------------------------------------

WIDTH = 1920
MARGIN = 32
COLUMN_GAP = 24
COLUMN_WIDTH = (WIDTH - 2 * MARGIN - COLUMN_GAP) // 2
HEADER_HEIGHT = 244
ROW_HEIGHT = 248
ROW_GAP = 12

BG = (14, 17, 23)
PANEL = (23, 27, 36)
PANEL_BORDER = (48, 56, 72)
CARD = (27, 32, 43)
CARD_BORDER = (52, 61, 78)
CARD_WIN_BORDER = (212, 175, 84)
TEXT = (236, 239, 246)
MUTED = (166, 176, 194)
DIM = (118, 128, 146)
RADIANT_COLOR = (92, 190, 112)
DIRE_COLOR = (224, 96, 100)
GOLD = (240, 198, 92)
BAR_BG = (45, 52, 66)

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_REGULAR_FONT = _ASSETS_DIR / "LiberationSans-Regular.ttf"
_BOLD_FONT = _ASSETS_DIR / "LiberationSans-Bold.ttf"


# ---------------------------------------------------------------------------
# Шрифты и текст
# ---------------------------------------------------------------------------


@lru_cache(maxsize=128)
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _BOLD_FONT if bold else _REGULAR_FONT
    candidates = [path]
    # Фолбэк для окружений, где ассеты не скопированы.
    candidates.extend(
        [
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf")
            if bold
            else Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
            if bold
            else Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ]
    )
    for candidate in candidates:
        try:
            return ImageFont.truetype(str(candidate), size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # очень старый Pillow
        return ImageFont.load_default()


def _clean(value: object) -> str:
    return " ".join(str(value).replace("\n", " ").replace("\r", " ").split())


def _text_width(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    return draw.textlength(text, font=font)


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: float) -> str:
    text = _clean(text)
    if max_width <= 0:
        return ""
    if _text_width(draw, text, font) <= max_width:
        return text
    ellipsis = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        candidate = text[:mid].rstrip() + ellipsis
        if _text_width(draw, candidate, font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    if lo <= 0:
        return ellipsis
    return text[:lo].rstrip() + ellipsis


def _draw_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font,
    fill,
    *,
    max_width: float | None = None,
) -> None:
    if max_width is not None:
        text = _fit_text(draw, text, font, max_width)
    draw.text(xy, _clean(text), font=font, fill=fill)


# ---------------------------------------------------------------------------
# Строки статистики игрока
# ---------------------------------------------------------------------------


def _player_lines(
    player: MatchPlayer,
    hero_names: Mapping[int, str],
    item_names: Mapping[int, str],
) -> list[str]:
    lines: list[str] = []
    apm = "—" if player.actions_per_min is None else str(_n(player.actions_per_min))
    lines.append(
        f"K/D/A {player.kills}/{player.deaths}/{player.assists} (KDA {player.kda:.2f}) · "
        f"LVL {player.level} · NW {_fmt(player.net_worth)} · GPM {_fmt(player.gold_per_min)} · "
        f"XPM {_fmt(player.xp_per_min)} · APM {apm}"
    )
    lines.append(
        f"LH/DN {player.last_hits}/{player.denies} · HD {_fmt(player.hero_damage)} · "
        f"TD {_fmt(player.tower_damage)} · HH {_fmt(player.hero_healing)} · "
        f"DMG taken {_fmt(_damage_taken_total(player))}"
    )

    obs = player.obs_placed if player.obs_placed is not None else player.observers_placed
    stuns = f"{_f(player.stuns):.1f}s"
    tfp_value = _f(player.teamfight_participation)
    tfp = tfp_value * 100.0 if tfp_value <= 1.0 else tfp_value
    lines.append(
        f"Wards {_n(obs)}/{_n(player.sen_placed)} · "
        f"Stacks {_n(player.camps_stacked)}/{_n(player.creeps_stacked)} · "
        f"Stuns {stuns} · TF {tfp:.0f}% · Buybacks {_n(player.buyback_count)} · "
        f"Roshan {_n(player.roshan_kills)} · Towers {_n(player.tower_kills)}"
    )

    extras: list[str] = []
    if player.firstblood_claimed:
        extras.append("First blood")
    if player.aghanims_scepter:
        extras.append("Aghs")
    if player.aghanims_shard:
        extras.append("Shard")
    if player.moonshard:
        extras.append("Moonshard")
    if player.pings:
        extras.append(f"Pings {_n(player.pings)}")
    if player.rank_tier:
        extras.append(f"Rank {format_rank_tier(player.rank_tier)}")
    if player.party_size:
        extras.append(f"Party {player.party_size}")
    if player.lane_role is not None or player.lane is not None:
        lane = _label(LANE_ROLE_LABELS, player.lane_role, "Lane")
        if player.lane is not None:
            lane += f" #{player.lane}"
        extras.append(f"Lane {lane}")
    if player.is_roaming:
        extras.append("Roaming")
    if player.randomed:
        extras.append("Randomed")
    if player.leaver_status:
        extras.append(f"Leaver {player.leaver_status}")
    if extras:
        lines.append(" · ".join(extras))

    runes = _format_runes(player.runes)
    multis = _format_multikills(player.multi_kills)
    streaks = _format_multikills(player.kill_streaks)
    extra_parts: list[str] = []
    if runes:
        extra_parts.append(f"Runes: {runes}")
    if multis:
        extra_parts.append(f"Multi-kills: {multis}")
    if streaks:
        extra_parts.append(f"Streaks: {streaks}")
    if extra_parts:
        lines.append(" · ".join(extra_parts))

    max_hit = player.max_hero_hit
    if isinstance(max_hit, dict) and max_hit.get("value") is not None:
        inflictor = str(max_hit.get("inflictor") or max_hit.get("key") or "").strip()
        suffix = f" ({inflictor})" if inflictor else ""
        lines.append(f"Max hit: {_fmt(max_hit.get('value'))}{suffix}")

    items = _player_items(player, item_names)
    backpack = _player_backpack(player, item_names)
    item_line = "Items: " + (", ".join(items) if items else "—")
    if backpack:
        item_line += " | Backpack: " + ", ".join(backpack)
    lines.append(item_line)

    neutral = _player_neutral_items(player, item_names)
    history = _neutral_history(player)
    if neutral or history:
        neutral_text = ", ".join(neutral) if neutral else "—"
        if history:
            neutral_text += f" | History: {history}"
        lines.append("Neutral: " + neutral_text)

    build = _ability_build(player.ability_upgrades_arr)
    if build:
        lines.append(f"Ability build: {build}")
    return lines


# ---------------------------------------------------------------------------
# Мини-графики в углу
# ---------------------------------------------------------------------------


def _draw_mini_bars(
    draw: ImageDraw.ImageDraw,
    *,
    x: int,
    y: int,
    w: int,
    h: int,
    title: str,
    values: Sequence[float],
    labels: Sequence[str],
    side_colors: Sequence[tuple[int, int, int]],
    value_formatter,
) -> None:
    title_font = _font(15, bold=True)
    label_font = _font(11)
    value_font = _font(11)
    draw.text((x, y), title, font=title_font, fill=TEXT)

    if not values:
        draw.text((x, y + 26), "Нет данных", font=label_font, fill=DIM)
        return

    top = y + 24
    row_height = (h - 24) / len(values)
    bar_height = max(5, min(9, int(row_height - 4)))
    label_width = 68
    value_width = 46
    bar_x = x + label_width
    bar_w = max(20, w - label_width - value_width - 8)
    max_value = max(values) if values else 0.0
    if max_value <= 0:
        max_value = 1.0

    for index, value in enumerate(values):
        row_y = top + index * row_height
        center_y = row_y + row_height / 2
        draw.text(
            (x, center_y),
            _fit_text(draw, labels[index], label_font, label_width - 6),
            font=label_font,
            fill=MUTED,
            anchor="lm",
        )
        # фон полосы
        draw.rounded_rectangle(
            (bar_x, center_y - bar_height / 2, bar_x + bar_w, center_y + bar_height / 2),
            radius=3,
            fill=BAR_BG,
        )
        ratio = max(0.0, float(value)) / max_value if max_value else 0.0
        filled = max(3.0, bar_w * ratio) if value > 0 else 0.0
        if filled > 0:
            draw.rounded_rectangle(
                (bar_x, center_y - bar_height / 2, bar_x + filled, center_y + bar_height / 2),
                radius=3,
                fill=side_colors[index],
            )
        draw.text(
            (x + w - 2, center_y),
            value_formatter(value),
            font=value_font,
            fill=TEXT,
            anchor="rm",
        )


def _draw_charts_panel(
    draw: ImageDraw.ImageDraw,
    *,
    x: int,
    y: int,
    w: int,
    h: int,
    players: Sequence[MatchPlayer],
    hero_names: Mapping[int, str],
) -> None:
    draw.rounded_rectangle((x, y, x + w, y + h), radius=16, fill=PANEL, outline=PANEL_BORDER, width=1)
    if not players:
        _draw_text(draw, (x + 14, y + 14), "KDA / GPM: нет данных", _font(15, bold=True), MUTED)
        return

    labels = [
        _hero_name(hero_names, player.hero_id)
        for player in players
    ]
    colors = [
        RADIANT_COLOR if player.is_radiant else DIRE_COLOR
        for player in players
    ]
    kda_values = [float(player.kda) for player in players]
    gpm_values = [float(player.gold_per_min) for player in players]

    gap = 14
    padding = 12
    chart_w = (w - 2 * padding - gap) // 2
    chart_h = h - 2 * padding
    _draw_mini_bars(
        draw,
        x=x + padding,
        y=y + padding - 4,
        w=chart_w,
        h=chart_h + 4,
        title="KDA (сравнение игроков)",
        values=kda_values,
        labels=labels,
        side_colors=colors,
        value_formatter=lambda value: f"{value:.2f}",
    )
    _draw_mini_bars(
        draw,
        x=x + padding + chart_w + gap,
        y=y + padding - 4,
        w=chart_w,
        h=chart_h + 4,
        title="GPM (сравнение игроков)",
        values=gpm_values,
        labels=labels,
        side_colors=colors,
        value_formatter=lambda value: f"{int(round(value))}",
    )


# ---------------------------------------------------------------------------
# Карточки и заголовок
# ---------------------------------------------------------------------------


def _draw_header(
    draw: ImageDraw.ImageDraw,
    match: MatchDetail,
    hero_names: Mapping[int, str],
    players: Sequence[MatchPlayer],
) -> None:
    _draw_text(draw, (MARGIN, 18), f"Матч {match.match_id}", _font(40, bold=True), TEXT)

    winner = match.winning_side
    score_text = (
        f"Radiant {match.radiant_score} — {match.dire_score} Dire  ·  "
        f"Победитель: {winner}"
    )
    _draw_text(draw, (MARGIN, 70), score_text, _font(26, bold=True), GOLD, max_width=WIDTH - 2 * MARGIN - 700)

    meta_parts = [
        format_duration(match.duration),
        _label(GAME_MODE_LABELS, match.game_mode, "Режим"),
        _label(LOBBY_TYPE_LABELS, match.lobby_type, "Лобби"),
        _label(REGION_LABELS, match.region, "Регион"),
        f"патч {match.patch}" if match.patch is not None else "патч —",
    ]
    if match.start_time:
        try:
            dt = datetime.fromtimestamp(match.start_time, tz=timezone.utc)
            meta_parts.append(dt.strftime("%d.%m.%Y %H:%M UTC"))
        except (OverflowError, OSError, ValueError):
            pass
    _draw_text(
        draw,
        (MARGIN, 108),
        " · ".join(meta_parts),
        _font(18),
        MUTED,
        max_width=WIDTH - 2 * MARGIN - 700,
    )

    extra_meta: list[str] = []
    if match.first_blood_time is not None:
        extra_meta.append(f"Первая кровь: {format_duration(match.first_blood_time)}")
    if match.radiant_name:
        extra_meta.append(f"Radiant: {match.radiant_name}")
    if match.dire_name:
        extra_meta.append(f"Dire: {match.dire_name}")
    if match.league and match.league.name:
        extra_meta.append(f"Турнир: {match.league.name}")
    if extra_meta:
        _draw_text(
            draw,
            (MARGIN, 138),
            " · ".join(extra_meta),
            _font(16),
            MUTED,
            max_width=WIDTH - 2 * MARGIN - 700,
        )

    panel_w = 670
    panel_h = 196
    panel_x = WIDTH - MARGIN - panel_w
    panel_y = 18
    _draw_charts_panel(
        draw,
        x=panel_x,
        y=panel_y,
        w=panel_w,
        h=panel_h,
        players=players,
        hero_names=hero_names,
    )

    # Подписи команд над колонками
    radiant_team = f" · {match.radiant_name}" if match.radiant_name else ""
    dire_team = f" · {match.dire_name}" if match.dire_name else ""
    _draw_text(
        draw,
        (MARGIN + 14, HEADER_HEIGHT - 42),
        f"RADIANT{radiant_team}",
        _font(20, bold=True),
        RADIANT_COLOR,
        max_width=COLUMN_WIDTH - 28,
    )
    _draw_text(
        draw,
        (MARGIN + COLUMN_WIDTH + COLUMN_GAP + 14, HEADER_HEIGHT - 42),
        f"DIRE{dire_team}",
        _font(20, bold=True),
        DIRE_COLOR,
        max_width=COLUMN_WIDTH - 28,
    )


def _draw_player_card(
    draw: ImageDraw.ImageDraw,
    *,
    x: int,
    y: int,
    player: MatchPlayer,
    hero_names: Mapping[int, str],
    item_names: Mapping[int, str],
    won: bool,
) -> None:
    side_color = RADIANT_COLOR if player.is_radiant else DIRE_COLOR
    border = CARD_WIN_BORDER if won else CARD_BORDER
    draw.rounded_rectangle(
        (x, y, x + COLUMN_WIDTH, y + ROW_HEIGHT),
        radius=14,
        fill=CARD,
        outline=border,
        width=2 if won else 1,
    )
    draw.rounded_rectangle(
        (x, y + 10, x + 8, y + ROW_HEIGHT - 10),
        radius=4,
        fill=side_color,
    )

    pad_left = 22
    max_width = COLUMN_WIDTH - pad_left - 16
    hero = _hero_name(hero_names, player.hero_id)
    name = _player_name(player)
    account = f" · ID {player.account_id}" if player.account_id else ""
    title = f"{hero} — {name}{account}"
    _draw_text(
        draw,
        (x + pad_left, y + 10),
        title,
        _font(24, bold=True),
        TEXT,
        max_width=max_width,
    )

    lines = _player_lines(player, hero_names, item_names)
    line_font = _font(15)
    line_y = y + 44
    line_step = 22
    max_lines = 9
    for index, line in enumerate(lines[:max_lines]):
        _draw_text(
            draw,
            (x + pad_left, line_y + index * line_step),
            line,
            line_font,
            TEXT if index < 3 else MUTED,
            max_width=max_width,
        )


def render_match_image(
    match: MatchDetail,
    hero_names: Mapping[int, str],
    item_names: Mapping[int, str],
) -> bytes:
    """Рисует PNG со статистикой всех игроков матча и возвращает байты."""
    players = list(match.players)
    radiant_players = [player for player in players if player.is_radiant]
    dire_players = [player for player in players if not player.is_radiant]
    rows = max(5, len(radiant_players), len(dire_players))
    height = HEADER_HEIGHT + rows * ROW_HEIGHT + max(0, rows - 1) * ROW_GAP + MARGIN

    image = Image.new("RGB", (WIDTH, height), BG)
    draw = ImageDraw.Draw(image)
    _draw_header(draw, match, hero_names, players[:10])

    won_radiant = bool(match.radiant_win)
    for column, side_players, side_x, side_won in (
        (0, radiant_players, MARGIN, won_radiant),
        (1, dire_players, MARGIN + COLUMN_WIDTH + COLUMN_GAP, bool(match.radiant_win) is False and match.radiant_win is not None),
    ):
        for row, player in enumerate(side_players[:rows]):
            y = HEADER_HEIGHT + row * (ROW_HEIGHT + ROW_GAP)
            _draw_player_card(
                draw,
                x=side_x,
                y=y,
                player=player,
                hero_names=hero_names,
                item_names=item_names,
                won=side_won,
            )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


__all__ = ["render_match_image", "WIDTH"]
