"""Чистая бизнес-логика: статистика игроков, драфт-контрпики, предметы.

Модуль не зависит от discord.py и HTTP, поэтому легко тестируется.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from config import (
    DEFAULT_ITEM_STAGES,
    DRAFT_COUNTERS_PER_ENEMY,
    DRAFT_MIN_MATCHUP_GAMES,
    DRAFT_TOP_OVERALL,
    ITEM_CANDIDATE_LIMIT,
    ITEM_POPULARITY_LIMIT,
    ITEM_PRESET_LABELS,
    ITEM_SITUATION_KEYWORDS,
    ITEM_SITUATION_PRESETS,
    ITEM_STAGE_KEYWORDS,
    ITEM_STAGE_LABELS,
    MIN_HERO_MATCHUP_GAMES,
    TOP_HEROES_LIMIT,
)
from models.opendota import (
    ConstantItem,
    HeroDuration,
    HeroMatchup,
    ItemPopularity,
    PlayerMatch,
)


# ---------------------------------------------------------------------------
# Статистика игрока
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HeroUsage:
    """Использование героя игроком."""

    hero_id: int
    games: int
    wins: int

    @property
    def win_rate(self) -> float:
        return self.wins / self.games * 100.0 if self.games else 0.0


@dataclass(frozen=True, slots=True)
class PlayerStats:
    """Агрегированная статистика игрока по последним матчам."""

    account_id: int
    matches_played: int
    wins: int
    losses: int
    kills: int
    deaths: int
    assists: int
    win_rate: float
    kda: float
    avg_kills: float
    avg_deaths: float
    avg_assists: float
    top_heroes: tuple[HeroUsage, ...]


def compute_player_stats(
    account_id: int,
    matches: Sequence[PlayerMatch],
    *,
    top_n: int = TOP_HEROES_LIMIT,
) -> PlayerStats:
    """Считает винрейт, KDA, средние K/D/A и топ героев.

    KDA = (сумма убийств + сумма assists) / max(1, сумма смертей).
    """
    total = len(matches)
    wins = sum(1 for match in matches if match.is_win)
    kills = sum(match.kills for match in matches)
    deaths = sum(match.deaths for match in matches)
    assists = sum(match.assists for match in matches)
    kda = (kills + assists) / max(1, deaths)

    hero_games: dict[int, int] = defaultdict(int)
    hero_wins: dict[int, int] = defaultdict(int)
    for match in matches:
        if match.hero_id <= 0:
            continue
        hero_games[match.hero_id] += 1
        if match.is_win:
            hero_wins[match.hero_id] += 1
    usage = [
        HeroUsage(hero_id=hero_id, games=games, wins=hero_wins[hero_id])
        for hero_id, games in hero_games.items()
    ]
    usage.sort(key=lambda item: (-item.games, -item.wins, item.hero_id))

    return PlayerStats(
        account_id=account_id,
        matches_played=total,
        wins=wins,
        losses=total - wins,
        kills=kills,
        deaths=deaths,
        assists=assists,
        win_rate=(wins / total * 100.0) if total else 0.0,
        kda=kda,
        avg_kills=(kills / total) if total else 0.0,
        avg_deaths=(deaths / total) if total else 0.0,
        avg_assists=(assists / total) if total else 0.0,
        top_heroes=tuple(usage[:top_n]),
    )


# ---------------------------------------------------------------------------
# Статистика героя
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DurationBucket:
    """Агрегированная корзина длительности матча."""

    label: str
    games: int
    wins: int

    @property
    def win_rate(self) -> float:
        return self.wins / self.games * 100.0 if self.games else 0.0


@dataclass(frozen=True, slots=True)
class HeroStatsSummary:
    """Сводка по герою: матчапы, длительности, лучшие/худшие соперники."""

    games: int
    wins: int
    win_rate: float
    best_matchups: tuple[HeroMatchup, ...]
    worst_matchups: tuple[HeroMatchup, ...]
    duration_buckets: tuple[DurationBucket, ...]

    @property
    def has_matchups(self) -> bool:
        return self.games > 0


def aggregate_duration_buckets(
    durations: Sequence[HeroDuration],
) -> tuple[DurationBucket, ...]:
    """Сворачивает бины OpenDota в 4 понятных диапазона."""
    labels = ("<20 мин", "20–29 мин", "30–39 мин", "40+ мин")
    games = [0, 0, 0, 0]
    wins = [0, 0, 0, 0]
    for item in durations:
        bin_seconds = item.duration_bin
        if bin_seconds < 20 * 60:
            idx = 0
        elif bin_seconds < 30 * 60:
            idx = 1
        elif bin_seconds < 40 * 60:
            idx = 2
        else:
            idx = 3
        games[idx] += item.games_played
        wins[idx] += item.wins
    return tuple(
        DurationBucket(label=label, games=count, wins=win_count)
        for label, count, win_count in zip(labels, games, wins)
        if count > 0
    )


def summarize_hero_stats(
    matchups: Sequence[HeroMatchup],
    durations: Sequence[HeroDuration],
    *,
    min_games: int = MIN_HERO_MATCHUP_GAMES,
    top_n: int = 3,
) -> HeroStatsSummary:
    """Собирает статистику героя из `/matchups` и `/durations`."""
    total_games = sum(item.games_played for item in matchups)
    total_wins = sum(item.wins for item in matchups)
    if total_games == 0:
        total_games = sum(item.games_played for item in durations)
        total_wins = sum(item.wins for item in durations)

    qualified = [item for item in matchups if item.games_played >= min_games]
    if not qualified:
        qualified = [item for item in matchups if item.games_played > 0]

    best = sorted(
        qualified,
        key=lambda item: (-item.win_rate, -item.games_played, item.hero_id),
    )[:top_n]
    worst = sorted(
        qualified,
        key=lambda item: (item.win_rate, -item.games_played, item.hero_id),
    )[:top_n]

    return HeroStatsSummary(
        games=total_games,
        wins=total_wins,
        win_rate=(total_wins / total_games * 100.0) if total_games else 0.0,
        best_matchups=tuple(best),
        worst_matchups=tuple(worst),
        duration_buckets=aggregate_duration_buckets(durations),
    )


# ---------------------------------------------------------------------------
# Драфт: контрпики
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CounterCandidate:
    """Кандидат в контрпик с суммарной статистикой."""

    hero_id: int
    wins: int
    games: int

    @property
    def win_rate(self) -> float:
        return self.wins / self.games * 100.0 if self.games else 0.0

    @property
    def advantage(self) -> float:
        """Перевес над средним 50% винрейтом (в процентных пунктах)."""
        return self.win_rate - 50.0


@dataclass(frozen=True, slots=True)
class EnemyCounters:
    """Лучшие контрпики на конкретного героя соперника."""

    enemy_hero_id: int
    candidates: tuple[CounterCandidate, ...]


@dataclass(frozen=True, slots=True)
class DraftRecommendation:
    """Результат рекомендаций по драфту."""

    enemy_hero_ids: tuple[int, ...]
    overall: tuple[CounterCandidate, ...]
    per_enemy: tuple[EnemyCounters, ...]


def build_draft_recommendations(
    enemy_hero_ids: Sequence[int],
    matchups_by_enemy: Mapping[int, Sequence[HeroMatchup]],
    *,
    min_games: int = DRAFT_MIN_MATCHUP_GAMES,
    per_enemy_limit: int = DRAFT_COUNTERS_PER_ENEMY,
    overall_limit: int = DRAFT_TOP_OVERALL,
) -> DraftRecommendation:
    """Агрегирует матчапы соперников и выбирает контрпиков.

    `matchups_by_enemy[E]` — строки из `/heroes/E/matchups`: каждая строка
    содержит героя C и статистику C против E. Пики соперников исключаются из
    рекомендаций; учитываются только матчапы с `games_played >= min_games`.
    """
    enemies = tuple(dict.fromkeys(enemy_hero_ids))
    excluded = set(enemies)
    per_enemy: list[EnemyCounters] = []
    combined_games: dict[int, int] = defaultdict(int)
    combined_wins: dict[int, int] = defaultdict(int)

    for enemy_id in enemies:
        rows = matchups_by_enemy.get(enemy_id, ())
        candidates: list[CounterCandidate] = []
        for row in rows:
            if row.hero_id in excluded or row.hero_id <= 0:
                continue
            if row.games_played < min_games:
                continue
            candidates.append(
                CounterCandidate(
                    hero_id=row.hero_id,
                    wins=row.wins,
                    games=row.games_played,
                )
            )
            combined_games[row.hero_id] += row.games_played
            combined_wins[row.hero_id] += row.wins
        candidates.sort(key=lambda c: (-c.win_rate, -c.games, c.hero_id))
        per_enemy.append(
            EnemyCounters(enemy_hero_id=enemy_id, candidates=tuple(candidates[:per_enemy_limit]))
        )

    overall_candidates = [
        CounterCandidate(hero_id=hero_id, wins=combined_wins[hero_id], games=games)
        for hero_id, games in combined_games.items()
        if games > 0
    ]
    overall_candidates.sort(key=lambda c: (-c.win_rate, -c.games, c.hero_id))

    return DraftRecommendation(
        enemy_hero_ids=enemies,
        overall=tuple(overall_candidates[:overall_limit]),
        per_enemy=tuple(per_enemy),
    )


# ---------------------------------------------------------------------------
# Предметы
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RecommendedItem:
    """Рекомендованный предмет с популярностью."""

    item_id: int
    name: str
    count: int
    share: float


@dataclass(frozen=True, slots=True)
class ItemRecommendations:
    """Результат подбора предметов по ситуации."""

    hero_id: int
    stages: tuple[str, ...]
    presets: tuple[str, ...]
    items: tuple[RecommendedItem, ...]
    fallback_used: bool


def detect_item_stages(situation: str) -> tuple[str, ...]:
    """Определяет стадии игры по ключевым словам; по умолчанию мид+лейт."""
    lowered = situation.lower()
    stages = [
        stage
        for stage, keywords in ITEM_STAGE_KEYWORDS.items()
        if any(keyword in lowered for keyword in keywords)
    ]
    if not stages:
        return DEFAULT_ITEM_STAGES
    return tuple(stages)


def detect_item_presets(situation: str) -> tuple[str, ...]:
    """Определяет тематические пресеты предметов по ситуации."""
    lowered = situation.lower()
    return tuple(
        preset
        for preset, keywords in ITEM_SITUATION_KEYWORDS.items()
        if any(keyword in lowered for keyword in keywords)
    )


def describe_item_context(stages: Sequence[str], presets: Sequence[str]) -> str:
    """Человекочитаемое описание распознанной ситуации."""
    stage_labels = [ITEM_STAGE_LABELS.get(stage, stage) for stage in stages]
    preset_labels = [ITEM_PRESET_LABELS.get(preset, preset) for preset in presets]
    parts = [f"стадии: {', '.join(stage_labels)}"]
    if preset_labels:
        parts.append(f"ситуация: {', '.join(preset_labels)}")
    return "; ".join(parts)


def recommend_items(
    hero_id: int,
    situation: str,
    popularity: ItemPopularity,
    items_by_id: Mapping[int, ConstantItem],
    *,
    limit: int = ITEM_POPULARITY_LIMIT,
) -> ItemRecommendations:
    """Подбирает предметы по популярности у героя и ключевым словам ситуации.

    Популярность суммируется по выбранным стадиям. Если распознан тематический
    пресет, остаются предметы, название которых содержит один из шаблонов
    пресета. Если совпадений нет — возвращаются самые популярные предметы с
    `fallback_used=True`.
    """
    stages = detect_item_stages(situation)
    presets = detect_item_presets(situation)

    counts: dict[int, int] = defaultdict(int)
    for stage in stages:
        for item_id, count in popularity.stage_items(stage).items():
            if count > 0:
                counts[item_id] += count
    candidates = [
        (item_id, count, items_by_id[item_id])
        for item_id, count in counts.items()
        if item_id in items_by_id
    ]
    candidates.sort(key=lambda row: (-row[1], row[2].display_name.lower(), row[0]))
    candidates = candidates[:ITEM_CANDIDATE_LIMIT]
    total_count = sum(count for _, count, _ in candidates)

    fallback_used = False
    if presets:
        patterns = tuple(
            pattern.lower()
            for preset in presets
            for pattern in ITEM_SITUATION_PRESETS.get(preset, ())
        )
        filtered = [
            row for row in candidates if any(pattern in row[2].display_name.lower() for pattern in patterns)
        ]
        if filtered:
            candidates = filtered
        else:
            fallback_used = True

    items = tuple(
        RecommendedItem(
            item_id=item_id,
            name=item.display_name,
            count=count,
            share=(count / total_count * 100.0) if total_count else 0.0,
        )
        for item_id, count, item in candidates[:limit]
    )
    return ItemRecommendations(
        hero_id=hero_id,
        stages=stages,
        presets=presets,
        items=items,
        fallback_used=fallback_used,
    )
