"""Тесты сборки Embed-отчётов по матчу и последним матчам."""

from __future__ import annotations

from bot.match_report import build_match_pages, build_recent_matches_pages
from config import EMBED_DESCRIPTION_LIMIT, EMBED_FIELD_VALUE_LIMIT
from models.opendota import (
    ChatEvent,
    LeagueInfo,
    MatchDetail,
    MatchPlayer,
    Objective,
    PickBan,
    PlayerMatch,
    Teamfight,
    TeamfightPlayer,
)

HERO_NAMES = {
    1: "Axe",
    2: "Lina",
    3: "Slardar",
    4: "Luna",
    5: "Invoker",
    6: "Rubick",
    7: "Jakiro",
    8: "Nature's Prophet",
    9: "Underlord",
    10: "Dark Willow",
    11: "Monkey King",
    12: "Spirit Breaker",
}
ITEM_NAMES = {
    1: "Blink Dagger",
    2: "Black King Bar",
    3: "Phase Boots",
    4: "Magic Wand",
    5: "Observer and Sentry Wards",
    6: "Aghanim's Scepter",
}


def _player(
    slot: int,
    hero_id: int,
    *,
    account_id: int | None = None,
    personaname: str = "Player",
    **overrides,
) -> MatchPlayer:
    data = {
        "account_id": account_id,
        "player_slot": slot,
        "hero_id": hero_id,
        "personaname": personaname,
        "kills": 10,
        "deaths": 2,
        "assists": 7,
        "net_worth": 25000,
        "total_gold": 26000,
        "total_xp": 30000,
        "gold": 1000,
        "gold_spent": 25000,
        "gold_per_min": 600,
        "xp_per_min": 700,
        "last_hits": 240,
        "denies": 12,
        "level": 25,
        "actions_per_min": 155,
        "hero_damage": 34500,
        "tower_damage": 5200,
        "hero_healing": 1100,
        "damage_taken": {"npc_dota_creep": 1000, "npc_dota_hero_lina": 500},
        "obs_placed": 12,
        "sen_placed": 8,
        "camps_stacked": 4,
        "creeps_stacked": 2,
        "runes": {"2": 1, "6": 2},
        "lane": 2,
        "lane_role": 2,
        "teamfight_participation": 0.72,
        "stuns": 45.2,
        "buyback_count": 1,
        "kill_streaks": {"3": 2},
        "multi_kills": {"2": 1},
        "roshan_kills": 1,
        "tower_kills": 3,
        "firstblood_claimed": 1,
        "aghanims_scepter": 1,
        "aghanims_shard": 1,
        "moonshard": 1,
        "pings": 42,
        "rank_tier": 75,
        "party_size": 5,
        "max_hero_hit": {"value": 1234, "inflictor": "axe_culling_blade"},
        "item_0": 1,
        "item_1": 2,
        "item_2": 3,
        "item_3": 4,
        "backpack_0": 5,
        "item_neutral": 6,
        "ability_upgrades_arr": [5001, 5001, 5001, 5002, 5002],
        "neutral_item_history": [{"item_neutral": "occult_bracelet", "time": 600}],
    }
    data.update(overrides)
    return MatchPlayer(**data)


def _match(**overrides) -> MatchDetail:
    players = [
        _player(0, 1, account_id=101, personaname="RadiantAxe"),
        _player(1, 2, account_id=102, personaname="RadiantLina"),
        _player(2, 3, account_id=103, personaname="RadiantSlardar"),
        _player(3, 4, account_id=104, personaname="RadiantLuna"),
        _player(4, 5, account_id=105, personaname="RadiantInvoker"),
        _player(128, 6, account_id=201, personaname="DireRubick"),
        _player(129, 7, account_id=202, personaname="DireJakiro"),
        _player(130, 8, account_id=203, personaname="DireNP"),
        _player(131, 9, account_id=204, personaname="DireUnderlord"),
        _player(132, 10, account_id=205, personaname="DireDW"),
    ]
    data = {
        "match_id": 9070284784,
        "radiant_win": False,
        "duration": 2519,
        "game_mode": 3,
        "lobby_type": 1,
        "radiant_score": 34,
        "dire_score": 43,
        "start_time": 1793463494,
        "patch": 60,
        "region": 3,
        "radiant_name": "Team Spirit",
        "dire_name": "Team Falcons",
        "radiant_team_id": 7119388,
        "dire_team_id": 8261500,
        "first_blood_time": 109,
        "human_players": 10,
        "engine": 1,
        "pre_game_duration": 90,
        "cluster": 271,
        "version": 22,
        "league": LeagueInfo(leagueid=20395, name="PARI UNIVERSE", tier="professional"),
        "series_id": 1162549,
        "series_type": 1,
        "comeback": 1381,
        "stomp": 21203,
        "radiant_gold_adv": [0, 172, -105, -44398],
        "radiant_xp_adv": [0, -32, 41, -40698],
        "replay_url": "http://replay271.valve.net/570/9070284784.dem.bz2",
        "players": players,
        "picks_bans": [
            PickBan(is_pick=True, hero_id=1, team=0, order=0),
            PickBan(is_pick=False, hero_id=6, team=1, order=1),
            PickBan(is_pick=True, hero_id=2, team=0, order=2),
            PickBan(is_pick=True, hero_id=3, team=1, order=3),
        ],
        "objectives": [
            Objective(time=65, type="CHAT_MESSAGE_COURIER_LOST", team=3, value=25),
            Objective(
                time=532,
                type="building_kill",
                unit="npc_dota_hero_furion",
                key="npc_dota_badguys_tower1_top",
                player_slot=0,
            ),
            Objective(time=1474, type="CHAT_MESSAGE_ROSHAN_KILL", team=3),
            Objective(time=1474, type="CHAT_MESSAGE_AEGIS_STOLEN", player_slot=3),
            Objective(time=1918, type="CHAT_MESSAGE_MINIBOSS_KILL", team=3, player_slot=129),
        ],
        "teamfights": [
            Teamfight(
                start=218,
                end=254,
                last_death=239,
                deaths=3,
                players=[
                    TeamfightPlayer(
                        deaths=1,
                        damage=500,
                        healing=100,
                        gold_delta=200,
                        xp_delta=150,
                    )
                    for _ in range(10)
                ],
            )
        ],
        "chat": [
            ChatEvent(time=-44, type="chatwheel", key="28006", slot=9, player_slot=132),
            ChatEvent(time=120, type="chat", key="gg wp", slot=0, player_slot=0),
        ],
    }
    data.update(overrides)
    return MatchDetail(**data)


def _assert_embed_limits(embed) -> None:
    assert len(embed) <= 6000
    assert len(embed.fields) <= 25
    assert len(embed.description or "") <= EMBED_DESCRIPTION_LIMIT
    for field in embed.fields:
        assert len(field.name) <= 256
        assert len(field.value) <= EMBED_FIELD_VALUE_LIMIT


def test_build_match_pages_contains_full_report_data() -> None:
    pages = build_match_pages(_match(), HERO_NAMES, ITEM_NAMES)
    assert len(pages) >= 7
    for embed in pages:
        _assert_embed_limits(embed)

    all_text = "\n".join(
        "\n".join(
            [embed.title or "", embed.description or ""]
            + [f"{field.name}\n{field.value}" for field in embed.fields]
        )
        for embed in pages
    )
    assert "Матч 9070284784" in all_text
    assert "Победитель: **Dire**" in all_text
    assert "PARI UNIVERSE" in all_text
    assert "Пики: Axe (#1), Lina (#3)" in all_text
    assert "Баны: Rubick (#2)" in all_text
    assert "APM **155**" in all_text
    assert "Blink Dagger, Black King Bar" in all_text
    assert "Бэкпак: Observer and Sentry Wards" in all_text
    assert "Прокачка способностей: 5001×3 → 5002×2" in all_text
    assert "Макс. удар: 1 234 (axe_culling_blade)" in all_text
    assert "Командные драки" in all_text
    assert "Цели и события" in all_text
    assert "убил Рошана" in all_text
    assert "Чат матча" in all_text
    assert "gg wp" in all_text
    assert "Стр. 1/" in (pages[0].footer.text or "")


def test_build_match_pages_draft_fallback_without_picks_bans() -> None:
    pages = build_match_pages(_match(picks_bans=None), HERO_NAMES, ITEM_NAMES)
    draft = pages[1]
    assert "picks_bans" in (draft.description or "")
    values = "\n".join(field.value for field in draft.fields)
    assert "Axe" in values and "Rubick" in values


def test_build_match_pages_minimal_match() -> None:
    minimal = MatchDetail(match_id=1, players=[])
    pages = build_match_pages(minimal, {}, {})
    assert len(pages) == 2
    assert "Матч 1" in (pages[0].title or "")
    assert "Драфт" in (pages[1].title or "")


def _recent_match(index: int, **overrides) -> PlayerMatch:
    data = {
        "match_id": 9000000000 + index,
        "hero_id": 1 + (index % 4),
        "player_slot": 0 if index % 2 == 0 else 128,
        "radiant_win": index % 2 == 0,
        "win": index % 2 == 0,
        "duration": 1800 + index,
        "game_mode": 23,
        "lobby_type": 7,
        "kills": 10,
        "deaths": 3,
        "assists": 8,
        "start_time": 1793463494 + index * 3600,
        "average_rank": 75,
        "xp_per_min": 650,
        "gold_per_min": 600,
        "hero_damage": 34500,
        "tower_damage": 5200,
        "hero_healing": 1100,
        "last_hits": 245,
        "lane": 2,
        "lane_role": 2,
        "is_roaming": False,
        "cluster": 271,
        "leaver_status": 0,
        "party_size": 2,
        "version": 22,
        "hero_variant": 0,
    }
    data.update(overrides)
    return PlayerMatch(**data)


def test_build_recent_matches_pages_shows_20_matches_and_stats() -> None:
    matches = [_recent_match(index) for index in range(20)]
    pages = build_recent_matches_pages(
        display_name="TestUser",
        persona_name="Arteezy",
        account_id=86745912,
        matches=matches,
        hero_names=HERO_NAMES,
    )
    assert len(pages) == 2
    for embed in pages:
        _assert_embed_limits(embed)
    text = "\n".join(embed.description or "" for embed in pages)
    assert "TestUser" in text and "Arteezy" in text
    assert "За 20 матчей: **10W–10L** (50.0%)" in text
    assert "GPM **600** / XPM **650**" in text
    assert "HD 34 500" in text
    assert "Lane Mid" in text
    assert "режим Turbo" in text
    assert "лобби Ranked" in text
    assert "ранг Divine 5" in text
    assert "Победа" in text and "Поражение" in text
    for index in range(20):
        assert f"`{9000000000 + index}`" in text
    footers = "\n".join(embed.footer.text or "" for embed in pages)
    assert "Стр. 1/2" in footers and "Стр. 2/2" in footers


def test_build_recent_matches_pages_empty() -> None:
    pages = build_recent_matches_pages(
        display_name="TestUser",
        persona_name="Hidden",
        account_id=1,
        matches=[],
        hero_names=HERO_NAMES,
    )
    assert len(pages) == 1
    assert "Матчей не найдено" in (pages[0].description or "")
    _assert_embed_limits(pages[0])
