"""Тесты чистой аналитики: игрок, герой, драфт, предметы."""

from __future__ import annotations

import pytest

from models.opendota import (
    ConstantItem,
    HeroDuration,
    HeroMatchup,
    ItemPopularity,
    PlayerMatch,
)
from services.analytics import (
    aggregate_duration_buckets,
    build_draft_recommendations,
    compute_player_stats,
    describe_item_context,
    detect_item_presets,
    detect_item_stages,
    recommend_items,
    summarize_hero_stats,
)


# ---------------------------------------------------------------------------
# Игрок
# ---------------------------------------------------------------------------


def _match(**kwargs) -> PlayerMatch:
    base = {"match_id": 1, "hero_id": 1, "kills": 5, "deaths": 2, "assists": 7}
    base.update(kwargs)
    return PlayerMatch(**base)


def test_compute_player_stats_basic() -> None:
    matches = [
        _match(match_id=1, hero_id=1, win=True, kills=10, deaths=2, assists=5),
        _match(match_id=2, hero_id=1, win=False, kills=3, deaths=4, assists=9),
        _match(match_id=3, hero_id=2, win=True, kills=7, deaths=1, assists=12),
        _match(match_id=4, hero_id=2, win=True, kills=0, deaths=0, assists=0),
    ]
    stats = compute_player_stats(42, matches)
    assert stats.account_id == 42
    assert stats.matches_played == 4
    assert stats.wins == 3 and stats.losses == 1
    assert stats.win_rate == 75.0
    assert stats.kills == 20 and stats.deaths == 7 and stats.assists == 26
    assert stats.kda == (20 + 26) / 7
    assert stats.avg_kills == 5.0
    assert stats.avg_deaths == 1.75
    assert stats.avg_assists == 6.5
    # Топ героев: оба по 2 игры, при равенстве — по числу побед.
    assert [(h.hero_id, h.games, h.wins) for h in stats.top_heroes] == [(2, 2, 2), (1, 2, 1)]
    assert stats.top_heroes[0].win_rate == 100.0


def test_compute_player_stats_empty_and_hidden_hero() -> None:
    stats = compute_player_stats(7, [])
    assert stats.matches_played == 0
    assert stats.win_rate == 0.0
    assert stats.kda == 0.0
    assert stats.top_heroes == ()

    # hero_id <= 0 не попадает в топ героев; win из player_slot + radiant_win.
    matches = [
        _match(hero_id=0, player_slot=0, radiant_win=True, win=None),
        _match(hero_id=5, player_slot=128, radiant_win=True, win=None),
    ]
    stats = compute_player_stats(7, matches)
    assert stats.wins == 1 and stats.losses == 1
    assert [h.hero_id for h in stats.top_heroes] == [5]


def test_compute_player_stats_top_n() -> None:
    matches = [_match(hero_id=i) for i in range(1, 6)]
    stats = compute_player_stats(1, matches, top_n=2)
    assert len(stats.top_heroes) == 2


# ---------------------------------------------------------------------------
# Герой
# ---------------------------------------------------------------------------


def test_aggregate_duration_buckets() -> None:
    durations = [
        HeroDuration(duration_bin=600, games_played=10, wins=6),
        HeroDuration(duration_bin=1500, games_played=20, wins=11),
        HeroDuration(duration_bin=2000, games_played=30, wins=15),
        HeroDuration(duration_bin=3000, games_played=40, wins=22),
    ]
    buckets = aggregate_duration_buckets(durations)
    assert [b.label for b in buckets] == ["<20 мин", "20–29 мин", "30–39 мин", "40+ мин"]
    assert [b.games for b in buckets] == [10, 20, 30, 40]
    assert buckets[0].win_rate == pytest.approx(60.0)
    assert buckets[1].win_rate == pytest.approx(55.0)


def test_aggregate_duration_buckets_merges_and_skips_empty() -> None:
    durations = [
        HeroDuration(duration_bin=600, games_played=5, wins=2),
        HeroDuration(duration_bin=900, games_played=5, wins=3),
        HeroDuration(duration_bin=3000, games_played=0, wins=0),
    ]
    buckets = aggregate_duration_buckets(durations)
    assert len(buckets) == 1
    assert buckets[0].games == 10 and buckets[0].wins == 5


def test_summarize_hero_stats_matchups() -> None:
    matchups = [
        HeroMatchup(hero_id=1, games_played=100, wins=60),  # 60%
        HeroMatchup(hero_id=2, games_played=100, wins=40),  # 40%
        HeroMatchup(hero_id=3, games_played=100, wins=55),  # 55%
        HeroMatchup(hero_id=4, games_played=100, wins=45),  # 45%
        HeroMatchup(hero_id=5, games_played=5, wins=5),  # ниже порога
    ]
    durations = [HeroDuration(duration_bin=1800, games_played=50, wins=25)]
    summary = summarize_hero_stats(matchups, durations, min_games=20, top_n=2)
    assert summary.games == 405
    assert summary.wins == 205
    assert summary.win_rate == 205 / 405 * 100
    assert [m.hero_id for m in summary.best_matchups] == [1, 3]
    assert [m.hero_id for m in summary.worst_matchups] == [2, 4]
    assert summary.has_matchups is True
    assert summary.duration_buckets[0].win_rate == 50.0


def test_summarize_hero_stats_fallback_when_no_qualified() -> None:
    matchups = [
        HeroMatchup(hero_id=1, games_played=5, wins=4),
        HeroMatchup(hero_id=2, games_played=3, wins=1),
    ]
    summary = summarize_hero_stats(matchups, [], min_games=20, top_n=3)
    assert [m.hero_id for m in summary.best_matchups] == [1, 2]
    assert [m.hero_id for m in summary.worst_matchups] == [2, 1]


def test_summarize_hero_stats_no_matchups_uses_durations() -> None:
    durations = [HeroDuration(duration_bin=1800, games_played=10, wins=7)]
    summary = summarize_hero_stats([], durations)
    assert summary.games == 10 and summary.wins == 7
    assert summary.win_rate == 70.0
    assert summary.best_matchups == ()
    assert summary.has_matchups is True
    empty = summarize_hero_stats([], [])
    assert empty.games == 0
    assert empty.has_matchups is False


# ---------------------------------------------------------------------------
# Драфт
# ---------------------------------------------------------------------------


def _row(hero_id: int, games: int, wins: int) -> HeroMatchup:
    return HeroMatchup(hero_id=hero_id, games_played=games, wins=wins)


def test_draft_recommendations_filters_and_aggregates() -> None:
    enemy_axe, enemy_sf = 2, 11
    matchups = {
        enemy_axe: [
            _row(10, 100, 60),  # 60%
            _row(20, 100, 55),  # 55%
            _row(30, 100, 50),  # 50%
            _row(40, 100, 45),  # 45%
            _row(50, 10, 10),  # мало игр
            _row(enemy_sf, 100, 99),  # сам соперник — исключить
            _row(enemy_axe, 100, 99),  # сам соперник — исключить
        ],
        enemy_sf: [
            _row(10, 100, 40),  # 40%
            _row(20, 100, 70),  # 70%
            _row(30, 50, 30),  # 60%
            _row(60, 50, 25),  # 50%
        ],
    }
    result = build_draft_recommendations(
        [enemy_axe, enemy_sf, enemy_axe],
        matchups,
        min_games=30,
        per_enemy_limit=3,
        overall_limit=4,
    )
    assert result.enemy_hero_ids == (enemy_axe, enemy_sf)
    axe_recs = result.per_enemy[0]
    assert axe_recs.enemy_hero_id == enemy_axe
    assert [(c.hero_id, round(c.win_rate, 2)) for c in axe_recs.candidates] == [
        (10, 60.0),
        (20, 55.0),
        (30, 50.0),
    ]
    sf_recs = result.per_enemy[1]
    assert [(c.hero_id, round(c.win_rate, 2)) for c in sf_recs.candidates] == [
        (20, 70.0),
        (30, 60.0),
        (60, 50.0),
    ]
    # Суммарно: 20 → 125/200=62.5%, 10 → 100/200=50%, 30 → 80/150≈53.3%, 60 → 50%.
    overall = [(c.hero_id, round(c.win_rate, 2), c.games) for c in result.overall]
    assert overall == [(20, 62.5, 200), (30, 53.33, 150), (10, 50.0, 200), (60, 50.0, 50)]


def test_draft_recommendations_handles_missing_and_small_samples() -> None:
    result = build_draft_recommendations(
        [2, 11],
        {2: [_row(10, 5, 5)], 11: []},
        min_games=30,
    )
    assert all(block.candidates == () for block in result.per_enemy)
    assert result.overall == ()


# ---------------------------------------------------------------------------
# Предметы
# ---------------------------------------------------------------------------


def _items() -> dict[int, ConstantItem]:
    return {
        1: ConstantItem(id=1, dname="Black King Bar"),
        2: ConstantItem(id=2, dname="Blink Dagger"),
        3: ConstantItem(id=3, dname="Aghanim's Scepter"),
        4: ConstantItem(id=4, dname="Boots of Speed"),
        5: ConstantItem(id=5, dname="Ghost Scepter"),
    }


def test_detect_item_stages_and_presets() -> None:
    assert detect_item_stages("против магии, мид") == ("mid",)
    assert detect_item_stages("старт") == ("start",)
    assert detect_item_stages("что-нибудь") == ("mid", "late")
    assert detect_item_stages("РАННИЙ ЛЕЙН и ЛЕЙТ") == ("early", "late")
    assert detect_item_presets("против магии") == ("magic_resist",)
    assert detect_item_presets("физик лейт") == ("physical",)
    assert detect_item_presets("непонятная ситуация") == ()
    assert describe_item_context(("mid",), ("magic_resist",)) == (
        "стадии: мид; ситуация: против магии"
    )
    assert describe_item_context(("late",), ()) == "стадии: лейт"


def test_recommend_items_filters_by_preset_and_stage() -> None:
    popularity = ItemPopularity(
        mid_game_items={"1": 50, "2": 100, "3": 30, "4": 10, "5": 70, "999": 500},
        late_game_items={"2": 10},
    )
    result = recommend_items(
        2, "против магии, мид", popularity, _items(), limit=5
    )
    assert result.hero_id == 2
    assert result.stages == ("mid",)
    assert result.presets == ("magic_resist",)
    assert result.fallback_used is False
    # В пресете magic_resist только Black King Bar (id 1) из доступных.
    assert [(i.item_id, i.name) for i in result.items] == [(1, "Black King Bar")]
    # share считается от суммы всех кандидатов стадии (50+100+30+10+70=260).
    assert result.items[0].share == pytest.approx(50 / 260 * 100)


def test_recommend_items_fallback_when_preset_has_no_matches() -> None:
    popularity = ItemPopularity(mid_game_items={"2": 100, "3": 50})
    result = recommend_items(2, "против магии, мид", popularity, _items(), limit=5)
    assert result.presets == ("magic_resist",)
    assert result.fallback_used is True
    assert [(i.item_id, i.count) for i in result.items] == [(2, 100), (3, 50)]
    assert round(result.items[0].share, 2) == 66.67


def test_recommend_items_sums_stages_and_limits() -> None:
    popularity = ItemPopularity(
        mid_game_items={"2": 30, "3": 20, "4": 10},
        late_game_items={"2": 30, "3": 40, "4": 5},
    )
    result = recommend_items(2, "мид лейт", popularity, _items(), limit=2)
    assert result.stages == ("mid", "late")
    assert result.presets == ()
    assert result.fallback_used is False
    # 2: 60, 3: 60, 4: 15 → при равном счёте — по алфавиту имён.
    assert [(i.item_id, i.count) for i in result.items] == [(3, 60), (2, 60)]
    assert round(result.items[0].share, 2) == 44.44


def test_recommend_items_empty_popularity() -> None:
    result = recommend_items(2, "мид", ItemPopularity(), _items())
    assert result.items == ()
    assert result.fallback_used is False
