"""Сборка Embed-отчётов по матчу и последним матчам игрока (OpenDota)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from itertools import groupby
from typing import Mapping, Sequence

import discord

from config import (
    DOTA_SIDE_DIRE,
    DOTA_SIDE_RADIANT,
    EMBED_COLOR_STATS,
    EMBED_DESCRIPTION_LIMIT,
    EMBED_FIELD_VALUE_LIMIT,
    GAME_MODE_LABELS,
    LANE_ROLE_LABELS,
    LOBBY_TYPE_LABELS,
    MATCH_REPORT_TEXT_PAGE_LIMIT,
    RECENT_MATCHES_PER_EMBED,
    REGION_LABELS,
    RUNE_LABELS,
)
from models.opendota import (
    MatchDetail,
    MatchPlayer,
    Objective,
    PickBan,
    PlayerMatch,
)
from utils.text import (
    format_discord_timestamp,
    format_duration,
    format_percent,
    format_rank_tier,
    truncate,
)

_OPENDOTA_MATCH_URL = "https://www.opendota.com/matches/{match_id}"


# ---------------------------------------------------------------------------
# Общие хелперы форматирования
# ---------------------------------------------------------------------------


def _n(value: int | float | None, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _f(value: float | int | None, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _fmt(value: int | float | None) -> str:
    """Число с пробелами между разрядами: 34500 → «34 500»."""
    if value is None:
        return "—"
    return f"{int(value):,}".replace(",", " ")


def _signed(value: int | float | None) -> str:
    if value is None:
        return "—"
    number = int(value)
    return f"+{_fmt(number)}" if number >= 0 else f"-{_fmt(abs(number))}"


def _label(mapping: Mapping[int, str], value: int | None, prefix: str) -> str:
    if value is None:
        return "—"
    return mapping.get(int(value), f"{prefix} #{value}")


def _hero_name(hero_names: Mapping[int, str], hero_id: int) -> str:
    if hero_id <= 0:
        return "Неизвестный герой"
    return hero_names.get(int(hero_id), f"Герой #{hero_id}")


def _item_name(item_names: Mapping[int, str], item_id: int | None) -> str | None:
    if not item_id:
        return None
    return item_names.get(int(item_id), f"Item #{item_id}")


def _player_name(player: MatchPlayer) -> str:
    if player.personaname and player.personaname != "Anonymous":
        return player.personaname
    if player.name:
        return player.name
    return "Anonymous"


def _format_runes(runes: Mapping[str, int] | None) -> str | None:
    if not runes:
        return None
    total = 0
    parts: list[str] = []
    try:
        items = sorted(runes.items(), key=lambda pair: (int(pair[0]), pair[1]))
    except (TypeError, ValueError):
        items = list(runes.items())
    for key, count in items:
        amount = _n(count)
        if amount <= 0:
            continue
        total += amount
        try:
            label = RUNE_LABELS.get(int(key), f"руна #{key}")
        except (TypeError, ValueError):
            label = f"руна #{key}"
        parts.append(f"{label}×{amount}")
    if not parts:
        return None
    return f"{total} ({', '.join(parts)})"


def _format_multikills(multikills: Mapping[str, int] | None) -> str | None:
    if not multikills:
        return None
    parts = [
        f"{key}×{_n(count)}"
        for key, count in sorted(multikills.items(), key=lambda pair: str(pair[0]))
        if _n(count) > 0
    ]
    return ", ".join(parts) if parts else None


def _ability_build(ability_ids: Sequence[int] | None) -> str | None:
    if not ability_ids:
        return None
    parts: list[str] = []
    for ability_id, group in groupby(int(value) for value in ability_ids):
        count = len(list(group))
        parts.append(f"{ability_id}×{count}" if count > 1 else str(ability_id))
    return " → ".join(parts)


def _damage_taken_total(player: MatchPlayer) -> int:
    if not player.damage_taken:
        return 0
    total = 0.0
    for value in player.damage_taken.values():
        if isinstance(value, (int, float)):
            total += float(value)
    return int(total)


def _player_items(player: MatchPlayer, item_names: Mapping[int, str]) -> list[str]:
    items = [
        name
        for item_id in (
            player.item_0,
            player.item_1,
            player.item_2,
            player.item_3,
            player.item_4,
            player.item_5,
        )
        if (name := _item_name(item_names, item_id))
    ]
    return items


def _player_backpack(player: MatchPlayer, item_names: Mapping[int, str]) -> list[str]:
    return [
        name
        for item_id in (player.backpack_0, player.backpack_1, player.backpack_2)
        if (name := _item_name(item_names, item_id))
    ]


def _player_neutral_items(player: MatchPlayer, item_names: Mapping[int, str]) -> list[str]:
    result: list[str] = []
    for item_id in (player.item_neutral, player.item_neutral2):
        name = _item_name(item_names, item_id)
        if name:
            result.append(name)
    return result


def _neutral_history(player: MatchPlayer) -> str | None:
    if not player.neutral_item_history:
        return None
    parts: list[str] = []
    for entry in player.neutral_item_history:
        if not isinstance(entry, dict):
            continue
        item = str(entry.get("item_neutral") or "").replace("_", " ").strip()
        if not item:
            continue
        time_value = entry.get("time")
        if isinstance(time_value, (int, float)):
            parts.append(f"{item} ({format_duration(time_value)})")
        else:
            parts.append(item)
    return ", ".join(parts) if parts else None


def _player_block(
    player: MatchPlayer,
    hero_names: Mapping[int, str],
    item_names: Mapping[int, str],
) -> str:
    """Подробная карточка одного игрока матча."""
    hero = _hero_name(hero_names, player.hero_id)
    name = _player_name(player)
    account = f" (`{player.account_id}`)" if player.account_id else ""
    lines: list[str] = [f"**{hero}** — {name}{account}"]

    lines.append(
        f"K/D/A **{player.kills}/{player.deaths}/{player.assists}** "
        f"(KDA {player.kda:.2f}) · LVL {player.level} · NW {_fmt(player.net_worth)} · "
        f"GPM {_fmt(player.gold_per_min)} · XPM {_fmt(player.xp_per_min)}"
    )
    apm = "—" if player.actions_per_min is None else str(player.actions_per_min)
    lines.append(
        f"LH/DN {player.last_hits}/{player.denies} · APM **{apm}** · "
        f"Урон: герои {_fmt(player.hero_damage)}, строения {_fmt(player.tower_damage)}, "
        f"лечение {_fmt(player.hero_healing)}, получено {_fmt(_damage_taken_total(player))}"
    )

    obs = player.obs_placed if player.obs_placed is not None else player.observers_placed
    sen = player.sen_placed
    stacks = f"{_n(player.camps_stacked)}/{_n(player.creeps_stacked)}"
    stuns = f"{_f(player.stuns):.1f} с"
    tfp_value = _f(player.teamfight_participation)
    tfp = tfp_value * 100.0 if tfp_value <= 1.0 else tfp_value
    lines.append(
        f"Варды: obs {_n(obs)} / sen {_n(sen)} · стаки лагерей/крипов {stacks} · "
        f"станы {stuns} · участие в драках {format_percent(tfp)}"
    )

    extras: list[str] = []
    extras.append(f"байбэки {_n(player.buyback_count)}")
    extras.append(f"Рошан {_n(player.roshan_kills)}")
    extras.append(f"башни {_n(player.tower_kills)}")
    if player.firstblood_claimed:
        extras.append("первая кровь")
    if player.aghanims_scepter:
        extras.append("Aghanim's Scepter")
    if player.aghanims_shard:
        extras.append("Aghanim's Shard")
    if player.moonshard:
        extras.append("Moonshard")
    if player.pings:
        extras.append(f"пинги {_n(player.pings)}")
    if player.rank_tier:
        extras.append(f"ранг {format_rank_tier(player.rank_tier)}")
    if player.party_size:
        extras.append(f"пати {player.party_size}")
    lines.append("Прочее: " + " · ".join(extras))

    runes = _format_runes(player.runes)
    rune_line = f"Руны: {runes}" if runes else None
    multis = _format_multikills(player.multi_kills)
    streaks = _format_multikills(player.kill_streaks)
    if multis or streaks or rune_line:
        pieces: list[str] = []
        if rune_line:
            pieces.append(rune_line)
        if multis:
            pieces.append(f"мультикиллы: {multis}")
        if streaks:
            pieces.append(f"серии: {streaks}")
        lines.append(" · ".join(pieces))

    max_hit = player.max_hero_hit
    if isinstance(max_hit, dict) and max_hit.get("value") is not None:
        hit_inflictor = str(max_hit.get("inflictor") or max_hit.get("key") or "").strip()
        suffix = f" ({hit_inflictor})" if hit_inflictor else ""
        lines.append(f"Макс. удар: {_fmt(max_hit.get('value'))}{suffix}")

    items = _player_items(player, item_names)
    backpack = _player_backpack(player, item_names)
    item_line = "Предметы: " + (", ".join(items) if items else "—")
    if backpack:
        item_line += " | Бэкпак: " + ", ".join(backpack)
    lines.append(item_line)

    neutral = _player_neutral_items(player, item_names)
    history = _neutral_history(player)
    if neutral or history:
        neutral_text = ", ".join(neutral) if neutral else "—"
        if history:
            neutral_text += f" · история: {history}"
        lines.append("Нейтральные: " + neutral_text)

    build = _ability_build(player.ability_upgrades_arr)
    if build:
        lines.append(f"Прокачка способностей: {build}")

    if player.is_roaming:
        lines.append("Роумер: да")

    return truncate("\n".join(lines), EMBED_FIELD_VALUE_LIMIT)


# ---------------------------------------------------------------------------
# Матч по ID: страницы отчёта
# ---------------------------------------------------------------------------


def _start_time_text(start_time: int) -> str:
    if not start_time:
        return "—"
    dt = datetime.fromtimestamp(start_time, tz=timezone.utc)
    return format_discord_timestamp(dt, "f") + f" ({format_discord_timestamp(dt, 'R')})"


def _max_advantage(values: Sequence[int] | None) -> tuple[int, int]:
    if not values:
        return 0, 0
    positive = max(values)
    negative = -min(values)
    return max(0, positive), max(0, negative)


def _overview_embed(match: MatchDetail) -> discord.Embed:
    embed = discord.Embed(
        title=f"⚔️ Матч {match.match_id}",
        color=EMBED_COLOR_STATS,
        url=_OPENDOTA_MATCH_URL.format(match_id=match.match_id),
    )
    description = [
        f"**Radiant {match.radiant_score} — {match.dire_score} Dire** · "
        f"Победитель: **{match.winning_side}**",
        f"Длительность: **{format_duration(match.duration)}** · Начало: {_start_time_text(match.start_time)}",
        "Режим: **{}** · Лобби: **{}** · Регион: **{}** · Патч: **{}**".format(
            _label(GAME_MODE_LABELS, match.game_mode, "Режим"),
            _label(LOBBY_TYPE_LABELS, match.lobby_type, "Лобби"),
            _label(REGION_LABELS, match.region, "Регион"),
            match.patch if match.patch is not None else "—",
        ),
    ]
    if match.first_blood_time is not None:
        description.append(f"Первая кровь: **{format_duration(match.first_blood_time)}**")
    embed.description = truncate("\n".join(description), EMBED_DESCRIPTION_LIMIT)

    team_lines: list[str] = []
    radiant_team = match.radiant_name or "—"
    dire_team = match.dire_name or "—"
    if match.radiant_team_id:
        radiant_team += f" (team_id `{match.radiant_team_id}`)"
    if match.dire_team_id:
        dire_team += f" (team_id `{match.dire_team_id}`)"
    team_lines.append(f"**Radiant:** {radiant_team}")
    team_lines.append(f"**Dire:** {dire_team}")
    embed.add_field(name="Команды", value="\n".join(team_lines), inline=False)

    adv_lines: list[str] = []
    gold_r, gold_d = _max_advantage(match.radiant_gold_adv)
    xp_r, xp_d = _max_advantage(match.radiant_xp_adv)
    adv_lines.append(f"Макс. преимущество по золоту: Radiant +{_fmt(gold_r)} / Dire +{_fmt(gold_d)}")
    adv_lines.append(f"Макс. преимущество по опыту: Radiant +{_fmt(xp_r)} / Dire +{_fmt(xp_d)}")
    if match.comeback:
        adv_lines.append(f"Comeback: {_fmt(match.comeback)}")
    if match.stomp:
        adv_lines.append(f"Stomp: {_fmt(match.stomp)}")
    embed.add_field(name="Преимущество", value="\n".join(adv_lines), inline=False)

    meta_lines: list[str] = []
    if match.league and match.league.name:
        league = match.league.name
        if match.league.tier:
            league += f" ({match.league.tier})"
        if match.league.leagueid:
            league += f" · league_id `{match.league.leagueid}`"
        meta_lines.append(f"Турнир: {league}")
    if match.series_id is not None:
        meta_lines.append(
            f"Серия: `{match.series_id}` · тип `{match.series_type if match.series_type is not None else '—'}`"
        )
    if match.human_players is not None:
        meta_lines.append(f"Human players: {match.human_players}")
    if match.engine is not None:
        meta_lines.append(f"Engine: {match.engine}")
    if match.pre_game_duration is not None:
        meta_lines.append(f"Pre-game: {format_duration(match.pre_game_duration)}")
    if match.cluster is not None:
        meta_lines.append(f"Cluster: {match.cluster}")
    if match.version is not None:
        meta_lines.append(f"Version: {match.version}")
    if match.pauses:
        meta_lines.append(f"Пауз: {len(match.pauses)}")
    if meta_lines:
        embed.add_field(name="Турнир и мета", value=truncate("\n".join(meta_lines), EMBED_FIELD_VALUE_LIMIT), inline=False)

    if match.replay_url:
        embed.add_field(name="Replay", value=truncate(match.replay_url, EMBED_FIELD_VALUE_LIMIT), inline=False)
    return embed


def _draft_embed(match: MatchDetail, hero_names: Mapping[int, str]) -> discord.Embed:
    embed = discord.Embed(title=f"🎯 Драфт матча {match.match_id}", color=EMBED_COLOR_STATS)
    picks_bans = list(match.picks_bans or [])
    if picks_bans:
        for team_code, side in ((0, DOTA_SIDE_RADIANT), (1, DOTA_SIDE_DIRE)):
            actions = sorted(
                (action for action in picks_bans if action.team == team_code),
                key=lambda action: action.order,
            )
            picks = [action for action in actions if action.is_pick]
            bans = [action for action in actions if not action.is_pick]

            def describe(action: PickBan) -> str:
                return f"{_hero_name(hero_names, action.hero_id)} (#{action.order + 1})"

            lines: list[str] = []
            lines.append("Пики: " + (", ".join(describe(action) for action in picks) if picks else "—"))
            lines.append("Баны: " + (", ".join(describe(action) for action in bans) if bans else "—"))
            embed.add_field(
                name=f"{side}: пики и баны",
                value=truncate("\n".join(lines), EMBED_FIELD_VALUE_LIMIT),
                inline=False,
            )
    else:
        # Фолбэк: если OpenDota не вернул picks_bans, показываем героев из состава.
        for side, predicate in (
            (DOTA_SIDE_RADIANT, lambda p: p.is_radiant),
            (DOTA_SIDE_DIRE, lambda p: not p.is_radiant),
        ):
            names = [
                _hero_name(hero_names, player.hero_id)
                for player in match.players
                if predicate(player)
            ]
            embed.add_field(
                name=f"{side}: герои",
                value=", ".join(names) if names else "Нет данных",
                inline=False,
            )
        embed.description = "OpenDota не вернул picks_bans — показаны только составы команд."
    return embed


def _team_totals(players: Sequence[MatchPlayer]) -> dict[str, int]:
    totals: dict[str, int] = defaultdict(int)
    count = max(1, len(players))
    for player in players:
        totals["kills"] += player.kills
        totals["deaths"] += player.deaths
        totals["assists"] += player.assists
        totals["net_worth"] += player.net_worth
        totals["total_gold"] += player.total_gold
        totals["total_xp"] += player.total_xp
        totals["gold_spent"] += player.gold_spent
        totals["gpm"] += player.gold_per_min
        totals["xpm"] += player.xp_per_min
        totals["last_hits"] += player.last_hits
        totals["denies"] += player.denies
        totals["hero_damage"] += _n(player.hero_damage)
        totals["tower_damage"] += _n(player.tower_damage)
        totals["hero_healing"] += _n(player.hero_healing)
        totals["damage_taken"] += _damage_taken_total(player)
        totals["obs"] += _n(player.obs_placed if player.obs_placed is not None else player.observers_placed)
        totals["sen"] += _n(player.sen_placed)
        totals["camps_stacked"] += _n(player.camps_stacked)
        totals["creeps_stacked"] += _n(player.creeps_stacked)
        totals["stuns"] += int(_f(player.stuns))
        totals["buybacks"] += _n(player.buyback_count)
        totals["roshan"] += _n(player.roshan_kills)
        totals["tower_kills"] += _n(player.tower_kills)
        totals["apm"] += _n(player.actions_per_min)
        totals["tf_participation"] += int(_f(player.teamfight_participation) * 100.0)
    totals["avg_gpm"] = totals["gpm"] // count
    totals["avg_xpm"] = totals["xpm"] // count
    totals["avg_apm"] = totals["apm"] // count
    totals["avg_tf"] = totals["tf_participation"] // count
    return totals


def _team_stats_value(totals: Mapping[str, int]) -> str:
    return "\n".join(
        [
            f"Убийства/смерти/ассисты: **{totals['kills']}/{totals['deaths']}/{totals['assists']}**",
            f"Net worth: **{_fmt(totals['net_worth'])}** · Gold spent: {_fmt(totals['gold_spent'])}",
            f"Средние GPM/XPM: **{totals['avg_gpm']}/{totals['avg_xpm']}** · APM: **{totals['avg_apm']}**",
            f"LH/DN: {totals['last_hits']}/{totals['denies']} · TF участие: {totals['avg_tf']}%",
            f"Урон героям: {_fmt(totals['hero_damage'])} · строениям: {_fmt(totals['tower_damage'])}",
            f"Лечение: {_fmt(totals['hero_healing'])} · получено урона: {_fmt(totals['damage_taken'])}",
            f"Варды obs/sen: {totals['obs']}/{totals['sen']} · стаки: {totals['camps_stacked']}/{totals['creeps_stacked']}",
            f"Станы: {totals['stuns']} с · байбэки: {totals['buybacks']}",
            f"Рошан: {totals['roshan']} · башни: {totals['tower_kills']}",
        ]
    )


def _team_stats_embed(match: MatchDetail) -> discord.Embed:
    embed = discord.Embed(title=f"📊 Командная статистика · матч {match.match_id}", color=EMBED_COLOR_STATS)
    radiant_players = [p for p in match.players if p.is_radiant]
    dire_players = [p for p in match.players if not p.is_radiant]
    radiant = _team_totals(radiant_players)
    dire = _team_totals(dire_players)
    embed.add_field(
        name=f"Radiant · счёт {match.radiant_score}",
        value=truncate(_team_stats_value(radiant), EMBED_FIELD_VALUE_LIMIT),
        inline=False,
    )
    embed.add_field(
        name=f"Dire · счёт {match.dire_score}",
        value=truncate(_team_stats_value(dire), EMBED_FIELD_VALUE_LIMIT),
        inline=False,
    )
    diff_lines = [
        f"Net worth: Radiant {_signed(radiant['net_worth'] - dire['net_worth'])}",
        f"Урон героям: Radiant {_signed(radiant['hero_damage'] - dire['hero_damage'])}",
        f"Урон строениям: Radiant {_signed(radiant['tower_damage'] - dire['tower_damage'])}",
        f"Лечение: Radiant {_signed(radiant['hero_healing'] - dire['hero_healing'])}",
    ]
    embed.add_field(name="Разница (Radiant − Dire)", value="\n".join(diff_lines), inline=False)
    return embed


def _players_embed(
    match: MatchDetail,
    *,
    radiant: bool,
    hero_names: Mapping[int, str],
    item_names: Mapping[int, str],
) -> discord.Embed | None:
    players = [player for player in match.players if player.is_radiant == radiant]
    if not players:
        return None
    side = DOTA_SIDE_RADIANT if radiant else DOTA_SIDE_DIRE
    embed = discord.Embed(title=f"🧙 {side} — игроки · матч {match.match_id}", color=EMBED_COLOR_STATS)
    for player in players:
        hero = _hero_name(hero_names, player.hero_id)
        name = _player_name(player)
        embed.add_field(
            name=truncate(f"{hero} — {name}", 256),
            value=_player_block(player, hero_names, item_names),
            inline=False,
        )
    return embed


def _side_label_from_player_slot(slot: int | None) -> str:
    if slot is None:
        return "—"
    return DOTA_SIDE_RADIANT if (slot & 128) == 0 else DOTA_SIDE_DIRE


def _player_by_slot(match: MatchDetail, slot: int | None) -> MatchPlayer | None:
    if slot is None:
        return None
    for player in match.players:
        if player.player_slot == slot:
            return player
    return None


def _teamfight_blocks(match: MatchDetail, hero_names: Mapping[int, str]) -> list[str]:
    blocks: list[str] = []
    for fight in match.teamfights or []:
        start = format_duration(fight.start)
        end = format_duration(fight.end)
        total_buybacks = sum(player.buybacks for player in fight.players)
        lines = [f"**{start}–{end}** · смертей: {fight.deaths} · байбэков: {total_buybacks}"]
        sides: dict[bool, dict[str, int]] = {
            True: defaultdict(int),
            False: defaultdict(int),
        }
        top_damage: dict[bool, tuple[int, str]] = {True: (0, "—"), False: (0, "—")}
        for index, tf_player in enumerate(fight.players):
            player = match.players[index] if index < len(match.players) else None
            is_radiant = player.is_radiant if player is not None else index < 5
            side = sides[is_radiant]
            side["damage"] += tf_player.damage
            side["healing"] += tf_player.healing
            side["gold"] += tf_player.gold_delta
            side["xp"] += tf_player.xp_delta
            side["deaths"] += tf_player.deaths
            side["buybacks"] += tf_player.buybacks
            if tf_player.damage > top_damage[is_radiant][0]:
                label = (
                    _hero_name(hero_names, player.hero_id)
                    if player is not None
                    else f"Игрок #{index + 1}"
                )
                top_damage[is_radiant] = (tf_player.damage, label)
        for is_radiant, side_name in ((True, DOTA_SIDE_RADIANT), (False, DOTA_SIDE_DIRE)):
            stats = sides[is_radiant]
            top_dmg, top_hero = top_damage[is_radiant]
            lines.append(
                f"{side_name}: урон {_fmt(stats['damage'])} (топ: {top_hero} {_fmt(top_dmg)}), "
                f"лечение {_fmt(stats['healing'])}, золото {_signed(stats['gold'])}, "
                f"опыт {_signed(stats['xp'])}"
            )
        blocks.append("\n".join(lines))
    return blocks


def _paginate_text(header: str, blocks: Sequence[str], limit: int) -> list[str]:
    """Разбивает большой текст на страницы не длиннее `limit` символов."""
    pages: list[str] = []
    current = header.strip()
    for block in blocks:
        block = truncate(block.strip(), limit)
        if not block:
            continue
        candidate = f"{current}\n\n{block}" if current else block
        if len(candidate) > limit and current:
            pages.append(current)
            current = block
        else:
            current = candidate
    if current:
        pages.append(current)
    return pages or [header.strip() or "Нет данных"]


def _building_description(key: str) -> tuple[str, str]:
    """Возвращает (сторона-владелец, описание строения) по ключу objective."""
    owner = "—"
    if "goodguys" in key:
        owner = DOTA_SIDE_RADIANT
    elif "badguys" in key:
        owner = DOTA_SIDE_DIRE
    remainder = key.replace("npc_dota_goodguys_", "").replace("npc_dota_badguys_", "")
    remainder = remainder.replace("npc_dota_", "")
    lane_names = {"top": "верх", "mid": "центр", "bot": "низ"}
    if remainder.startswith("tower"):
        number = remainder[5]
        lane = remainder.split("_", 1)[1] if "_" in remainder else ""
        suffix = f" ({lane_names.get(lane, lane)})" if lane else ""
        return owner, f"башня {number}{suffix}"
    if "rax" in remainder or "barracks" in remainder:
        lane = remainder.rsplit("_", 1)[-1]
        kind = "дальние" if "range" in remainder else "ближние"
        suffix = f" ({lane_names.get(lane, lane)})" if lane in lane_names else ""
        return owner, f"казармы ({kind}{suffix})"
    if "fort" in remainder:
        return owner, "Трон"
    if "shrine" in remainder:
        return owner, "святилище"
    return owner, remainder.replace("_", " ")


def _killer_label(objective: Objective, match: MatchDetail, hero_names: Mapping[int, str]) -> str:
    player = _player_by_slot(match, objective.player_slot)
    if player is not None:
        hero = _hero_name(hero_names, player.hero_id)
        return f"{hero} ({_player_name(player)})"
    unit = objective.unit or ""
    if unit.startswith("npc_dota_hero_"):
        return unit.removeprefix("npc_dota_hero_").replace("_", " ").title()
    if "goodguys" in unit:
        return "крипы Radiant"
    if "badguys" in unit:
        return "крипы Dire"
    return unit or "неизвестно"


def _team_code_side(team: int | None) -> str:
    if team == 2:
        return DOTA_SIDE_RADIANT
    if team == 3:
        return DOTA_SIDE_DIRE
    return "—"


def _objective_summary(match: MatchDetail) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    towers = {DOTA_SIDE_RADIANT: 0, DOTA_SIDE_DIRE: 0}
    rax = {DOTA_SIDE_RADIANT: 0, DOTA_SIDE_DIRE: 0}
    roshan = {DOTA_SIDE_RADIANT: 0, DOTA_SIDE_DIRE: 0}
    for objective in match.objectives or []:
        if objective.type == "building_kill":
            owner, description = _building_description(objective.key or "")
            if owner == "—":
                continue
            enemy = DOTA_SIDE_DIRE if owner == DOTA_SIDE_RADIANT else DOTA_SIDE_RADIANT
            if description.startswith("башня") or description == "Трон":
                towers[enemy] += 1
            elif description.startswith("казармы"):
                rax[enemy] += 1
        elif objective.type == "CHAT_MESSAGE_ROSHAN_KILL":
            side = _team_code_side(objective.team)
            if side != "—":
                roshan[side] += 1
    return towers, rax, roshan


def _objective_line(
    objective: Objective,
    match: MatchDetail,
    hero_names: Mapping[int, str],
) -> str:
    time_text = format_duration(objective.time)
    kind = objective.type
    if kind == "building_kill":
        owner, description = _building_description(objective.key or "")
        enemy = DOTA_SIDE_DIRE if owner == DOTA_SIDE_RADIANT else DOTA_SIDE_RADIANT
        killer = _killer_label(objective, match, hero_names)
        if owner == "—":
            return f"`{time_text}` башня/строение: {description} — {killer}"
        return f"`{time_text}` {enemy} снёс: {owner} {description} — {killer}"
    if kind == "CHAT_MESSAGE_ROSHAN_KILL":
        side = _team_code_side(objective.team)
        return f"`{time_text}` {side} убил Рошана"
    if kind == "CHAT_MESSAGE_AEGIS":
        return f"`{time_text}` {_killer_label(objective, match, hero_names)} подобрал Aegis"
    if kind == "CHAT_MESSAGE_AEGIS_STOLEN":
        return f"`{time_text}` {_killer_label(objective, match, hero_names)} украл Aegis"
    if kind == "CHAT_MESSAGE_COURIER_LOST":
        side = _team_code_side(objective.team)
        value = f" (+{_fmt(objective.value)} золота)" if objective.value else ""
        return f"`{time_text}` {side} потерял курьера{value}"
    if kind == "CHAT_MESSAGE_MINIBOSS_KILL":
        side = _team_code_side(objective.team)
        killer = _killer_label(objective, match, hero_names)
        return f"`{time_text}` {side} убил Tormentor — {killer}"
    if kind:
        side = _team_code_side(objective.team)
        detail = objective.key or objective.unit or ""
        return f"`{time_text}` {kind} {side} {detail}".strip()
    return f"`{time_text}` событие"


def _objectives_pages(
    match: MatchDetail,
    hero_names: Mapping[int, str],
) -> list[discord.Embed] | None:
    objectives = list(match.objectives or [])
    if not objectives:
        return None
    towers, rax, roshan = _objective_summary(match)
    aegis = {DOTA_SIDE_RADIANT: 0, DOTA_SIDE_DIRE: 0}
    couriers = {DOTA_SIDE_RADIANT: 0, DOTA_SIDE_DIRE: 0}
    tormentors = {DOTA_SIDE_RADIANT: 0, DOTA_SIDE_DIRE: 0}
    for objective in objectives:
        side = _team_code_side(objective.team)
        if objective.type in {"CHAT_MESSAGE_AEGIS", "CHAT_MESSAGE_AEGIS_STOLEN"}:
            slot_side = _side_label_from_player_slot(objective.player_slot)
            if slot_side != "—":
                aegis[slot_side] += 1
        elif objective.type == "CHAT_MESSAGE_COURIER_LOST" and side != "—":
            couriers[side] += 1
        elif objective.type == "CHAT_MESSAGE_MINIBOSS_KILL" and side != "—":
            tormentors[side] += 1

    header_lines = [
        "**Итоги по целям**",
        f"Radiant: башни/Трон {towers[DOTA_SIDE_RADIANT]} · казармы {rax[DOTA_SIDE_RADIANT]} · "
        f"Рошан {roshan[DOTA_SIDE_RADIANT]} · Aegis {aegis[DOTA_SIDE_RADIANT]} · "
        f"курьеры потеряны {couriers[DOTA_SIDE_RADIANT]} · Tormentor {tormentors[DOTA_SIDE_RADIANT]}",
        f"Dire: башни/Трон {towers[DOTA_SIDE_DIRE]} · казармы {rax[DOTA_SIDE_DIRE]} · "
        f"Рошан {roshan[DOTA_SIDE_DIRE]} · Aegis {aegis[DOTA_SIDE_DIRE]} · "
        f"курьеры потеряны {couriers[DOTA_SIDE_DIRE]} · Tormentor {tormentors[DOTA_SIDE_DIRE]}",
        "**Хронология событий**",
    ]
    header = "\n".join(header_lines)
    lines = [_objective_line(objective, match, hero_names) for objective in objectives]
    text_pages = _paginate_text(header, lines, MATCH_REPORT_TEXT_PAGE_LIMIT)
    pages: list[discord.Embed] = []
    for text in text_pages:
        embed = discord.Embed(
            title=f"🏰 Цели и события · матч {match.match_id}",
            description=text,
            color=EMBED_COLOR_STATS,
        )
        pages.append(embed)
    return pages


def _chat_pages(match: MatchDetail) -> list[discord.Embed] | None:
    chat = list(match.chat or [])
    if not chat:
        return None
    text_messages = [event for event in chat if event.type == "chat" and event.key]
    chatwheels = [event for event in chat if event.type != "chat"]
    if not text_messages:
        return None
    blocks: list[str] = []
    for event in text_messages:
        player = _player_by_slot(match, event.player_slot)
        if player is not None:
            name = _player_name(player)
        elif event.slot is not None:
            name = f"Игрок #{event.slot + 1}"
        else:
            name = "?"
        blocks.append(f"`{format_duration(event.time)}` **{name}**: {event.key}")
    header = (
        f"Текстовых сообщений: {len(text_messages)} · колесо чата/прочее: {len(chatwheels)}"
    )
    text_pages = _paginate_text(header, blocks, MATCH_REPORT_TEXT_PAGE_LIMIT)
    return [
        discord.Embed(
            title=f"💬 Чат матча {match.match_id}",
            description=text,
            color=EMBED_COLOR_STATS,
        )
        for text in text_pages
    ]


def _tag_pages(pages: list[discord.Embed], footer: str) -> list[discord.Embed]:
    total = len(pages)
    for index, embed in enumerate(pages, start=1):
        text = f"Стр. {index}/{total} · {footer}" if total > 1 else footer
        embed.set_footer(text=truncate(text, 2048))
    return pages


def build_match_pages(
    match: MatchDetail,
    hero_names: Mapping[int, str],
    item_names: Mapping[int, str],
) -> list[discord.Embed]:
    """Собирает все страницы подробного отчёта по матчу."""
    pages: list[discord.Embed] = [_overview_embed(match), _draft_embed(match, hero_names)]
    if match.players:
        pages.append(_team_stats_embed(match))
        radiant_page = _players_embed(
            match, radiant=True, hero_names=hero_names, item_names=item_names
        )
        if radiant_page is not None:
            pages.append(radiant_page)
        dire_page = _players_embed(
            match, radiant=False, hero_names=hero_names, item_names=item_names
        )
        if dire_page is not None:
            pages.append(dire_page)

    fight_blocks = _teamfight_blocks(match, hero_names)
    if fight_blocks:
        for text in _paginate_text("", fight_blocks, MATCH_REPORT_TEXT_PAGE_LIMIT):
            pages.append(
                discord.Embed(
                    title=f"⚔️ Командные драки · матч {match.match_id}",
                    description=text,
                    color=EMBED_COLOR_STATS,
                )
            )

    objective_pages = _objectives_pages(match, hero_names)
    if objective_pages:
        pages.extend(objective_pages)
    chat_pages = _chat_pages(match)
    if chat_pages:
        pages.extend(chat_pages)

    footer = (
        "OpenDota · /matches/{id} · кэш 15 минут · "
        "APM, драфт, предметы, драки и цели — всё из ответа OpenDota".format(id=match.match_id)
    )
    return _tag_pages(pages, footer)


# ---------------------------------------------------------------------------
# Последние 20 матчей игрока
# ---------------------------------------------------------------------------


def _average(values: Sequence[int | float | None]) -> float:
    clean = [float(value) for value in values if value is not None]
    return sum(clean) / len(clean) if clean else 0.0


def _recent_summary_header(
    *,
    display_name: str,
    persona_name: str,
    account_id: int,
    matches: Sequence[PlayerMatch],
) -> str:
    lines = [f"**{display_name}** · Steam: **{persona_name}** · account_id `{account_id}`"]
    total = len(matches)
    if total == 0:
        lines.append("Матчей не найдено: профиль Dota 2 может быть скрыт или ещё не проиндексирован.")
        return "\n".join(lines)
    wins = sum(1 for match in matches if match.is_win)
    losses = total - wins
    kills = sum(match.kills for match in matches)
    deaths = sum(match.deaths for match in matches)
    assists = sum(match.assists for match in matches)
    kda = (kills + assists) / max(1, deaths)
    avg_gpm = _average([match.gold_per_min for match in matches])
    avg_xpm = _average([match.xp_per_min for match in matches])
    avg_hd = _average([match.hero_damage for match in matches])
    avg_td = _average([match.tower_damage for match in matches])
    avg_hh = _average([match.hero_healing for match in matches])
    avg_lh = _average([match.last_hits for match in matches])
    avg_duration = _average([match.duration for match in matches])
    lines.append(
        f"За {total} матчей: **{wins}W–{losses}L** ({format_percent(wins / total * 100.0)}) · "
        f"KDA **{kda:.2f}** · GPM **{avg_gpm:.0f}** / XPM **{avg_xpm:.0f}**"
    )
    lines.append(
        f"В среднем: HD {_fmt(avg_hd)} · TD {_fmt(avg_td)} · HH {_fmt(avg_hh)} · "
        f"LH {_fmt(avg_lh)} · длительность {format_duration(avg_duration)}"
    )
    return "\n".join(lines)


def _recent_match_block(
    index: int,
    match: PlayerMatch,
    hero_names: Mapping[int, str],
) -> str:
    hero = _hero_name(hero_names, match.hero_id)
    result = "✅ Победа" if match.is_win else "❌ Поражение"
    date = "—"
    if match.start_time:
        dt = datetime.fromtimestamp(match.start_time, tz=timezone.utc)
        date = format_discord_timestamp(dt, "d") + " " + format_discord_timestamp(dt, "t")
    side = _side_label_from_player_slot(match.player_slot)
    first = (
        f"**#{index}** {date} · **{hero}** · {result} · {side} · "
        f"{format_duration(match.duration)} · match_id `{match.match_id}`"
    )
    kda_ratio = (match.kills + match.assists) / max(1, match.deaths)
    parts = [f"**{match.kills}/{match.deaths}/{match.assists}** (KDA {kda_ratio:.2f})"]
    if match.gold_per_min is not None or match.xp_per_min is not None:
        parts.append(
            f"GPM {_fmt(match.gold_per_min)} / XPM {_fmt(match.xp_per_min)}"
        )
    if match.last_hits is not None:
        parts.append(f"LH {match.last_hits}")
    if match.hero_damage is not None:
        parts.append(f"HD {_fmt(match.hero_damage)}")
    if match.tower_damage is not None:
        parts.append(f"TD {_fmt(match.tower_damage)}")
    if match.hero_healing is not None:
        parts.append(f"HH {_fmt(match.hero_healing)}")
    if match.lane_role is not None or match.lane is not None:
        lane = _label(LANE_ROLE_LABELS, match.lane_role, "Lane")
        if match.lane is not None:
            lane += f" (lane {match.lane})"
        parts.append(f"Lane {lane}")
    parts.append(f"режим {_label(GAME_MODE_LABELS, match.game_mode, 'mode')}")
    parts.append(f"лобби {_label(LOBBY_TYPE_LABELS, match.lobby_type, 'lobby')}")
    if match.average_rank is not None:
        parts.append(f"ранг {format_rank_tier(match.average_rank)}")
    if match.party_size is not None:
        parts.append(f"пати {match.party_size}")
    if match.is_roaming:
        parts.append("роумер")
    if match.leaver_status:
        parts.append(f"leaver {match.leaver_status}")
    if match.hero_variant:
        parts.append(f"variant {match.hero_variant}")
    if match.cluster is not None:
        parts.append(f"cluster {match.cluster}")
    if match.version is not None:
        parts.append(f"v{match.version}")
    second = " · ".join(parts)
    return truncate(first + "\n" + second, EMBED_DESCRIPTION_LIMIT)


def build_recent_matches_pages(
    *,
    display_name: str,
    persona_name: str,
    account_id: int,
    matches: Sequence[PlayerMatch],
    hero_names: Mapping[int, str],
) -> list[discord.Embed]:
    """Собирает страницы со списком последних матчей (до 20) и их данными."""
    header = _recent_summary_header(
        display_name=display_name,
        persona_name=persona_name,
        account_id=account_id,
        matches=matches,
    )
    blocks = [
        _recent_match_block(index, match, hero_names)
        for index, match in enumerate(matches, start=1)
    ]
    if not blocks:
        pages_text = [header]
    else:
        pages_text = []
        for start in range(0, len(blocks), RECENT_MATCHES_PER_EMBED):
            chunk = blocks[start : start + RECENT_MATCHES_PER_EMBED]
            text = (f"{header}\n\n" if start == 0 else "") + "\n\n".join(chunk)
            pages_text.append(truncate(text, EMBED_DESCRIPTION_LIMIT))

    pages: list[discord.Embed] = []
    for text in pages_text:
        embed = discord.Embed(
            title=f"📜 Последние матчи — {display_name}",
            description=text,
            color=EMBED_COLOR_STATS,
        )
        pages.append(embed)
    footer = (
        "OpenDota · /players/{id}/recentMatches · кэш 5 минут · "
        "нажмите кнопку матча — PNG со статистикой всех игроков".format(id=account_id)
    )
    return _tag_pages(pages, footer)


__all__ = [
    "build_match_pages",
    "build_recent_matches_pages",
]
