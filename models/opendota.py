"""Pydantic-схемы ответов OpenDota и общие игровые модели."""

from __future__ import annotations

from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class OpenDotaModel(BaseModel):
    """Базовая модель: лишние поля OpenDota игнорируются."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class Hero(OpenDotaModel):
    """Герой из `GET /heroes`."""

    id: int
    name: str
    localized_name: str
    primary_attr: str = "all"
    attack_type: str = "Melee"
    roles: list[str] = Field(default_factory=list)

    @property
    def display_name(self) -> str:
        return self.localized_name or self.name


class SteamProfile(OpenDotaModel):
    """Публичный профиль Steam из ответа OpenDota."""

    account_id: int | None = None
    personaname: str = "Unknown"
    name: str | None = None
    avatarfull: str | None = None
    profileurl: str | None = None
    steamid: str | None = None
    plus: bool = False


class PlayerProfile(OpenDotaModel):
    """Ответ `GET /players/{account_id}`."""

    profile: SteamProfile | None = None
    rank_tier: int | None = None
    leaderboard_rank: int | None = None
    computed_mmr: float | None = None
    computed_mmr_turbo: float | None = None


class PlayerMatch(OpenDotaModel):
    """Краткая информация о матче игрока из `GET /players/{id}/matches`
    и `GET /players/{id}/recentMatches`."""

    match_id: int
    hero_id: int = 0
    player_slot: int | None = None
    radiant_win: bool | None = None
    win: bool | None = None
    duration: int = 0
    game_mode: int = 0
    lobby_type: int = 0
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    start_time: int = 0
    average_rank: int | None = None
    xp_per_min: int | None = None
    gold_per_min: int | None = None
    hero_variant: int | None = None
    # Дополнительные поля, которые OpenDota отдаёт в recentMatches
    hero_damage: int | None = None
    tower_damage: int | None = None
    hero_healing: int | None = None
    last_hits: int | None = None
    lane: int | None = None
    lane_role: int | None = None
    is_roaming: bool | None = None
    cluster: int | None = None
    leaver_status: int | None = None
    party_size: int | None = None
    version: int | None = None

    @property
    def is_win(self) -> bool:
        """Определяет победу: поле `win` либо вычисление по стороне и Radiant.

        В актуальном ответе OpenDota поле `win` может отсутствовать, поэтому
        используем `player_slot` и `radiant_win`.
        """
        if self.win is not None:
            return bool(self.win)
        if self.radiant_win is None or self.player_slot is None:
            return False
        is_radiant = (self.player_slot & 128) == 0
        return is_radiant == bool(self.radiant_win)


class HeroMatchup(OpenDotaModel):
    """Строка `GET /heroes/{hero_id}/matchups`.

    OpenDota в разных версиях отдаёт `games_played`/`wins` или
    `game_count`/`win_count`; поддерживаем оба варианта.
    """

    hero_id: int
    games_played: int = Field(
        default=0, validation_alias=AliasChoices("games_played", "game_count")
    )
    wins: int = Field(default=0, validation_alias=AliasChoices("wins", "win_count"))
    advantage: float | None = None

    @property
    def win_rate(self) -> float:
        return (self.wins / self.games_played * 100.0) if self.games_played else 0.0


class HeroDuration(OpenDotaModel):
    """Строка `GET /heroes/{hero_id}/durations`."""

    duration_bin: int = Field(
        default=0, validation_alias=AliasChoices("duration_bin", "duration")
    )
    games_played: int = Field(
        default=0, validation_alias=AliasChoices("games_played", "games")
    )
    wins: int = Field(default=0, validation_alias=AliasChoices("wins", "win_count"))

    @property
    def win_rate(self) -> float:
        return (self.wins / self.games_played * 100.0) if self.games_played else 0.0


class ItemPopularity(OpenDotaModel):
    """Ответ `GET /heroes/{hero_id}/itemPopularity`."""

    start_game_items: dict[str, int] = Field(default_factory=dict)
    early_game_items: dict[str, int] = Field(default_factory=dict)
    mid_game_items: dict[str, int] = Field(default_factory=dict)
    late_game_items: dict[str, int] = Field(default_factory=dict)

    def stage_items(self, stage: str) -> dict[int, int]:
        """Возвращает популярность предметов для стадии игры (id -> count)."""
        raw_map: dict[str, int]
        if stage == "start":
            raw_map = self.start_game_items
        elif stage == "early":
            raw_map = self.early_game_items
        elif stage == "mid":
            raw_map = self.mid_game_items
        else:
            raw_map = self.late_game_items
        result: dict[int, int] = {}
        for raw_id, count in raw_map.items():
            try:
                result[int(raw_id)] = int(count)
            except (TypeError, ValueError):
                continue
        return result


class PickBan(OpenDotaModel):
    """Пик или бан в драфте матча (`picks_bans`)."""

    is_pick: bool = True
    hero_id: int = 0
    team: int = 0
    order: int = 0


class Objective(OpenDotaModel):
    """Событие матча из `objectives`: башни, Рошан, курьеры, аегис и т.п."""

    time: int = 0
    type: str = ""
    team: int | None = None
    unit: str | None = None
    key: str | None = None
    slot: int | None = None
    player_slot: int | None = None
    value: int | None = None
    killer: int | None = None


class TeamfightPlayer(OpenDotaModel):
    """Вклад игрока в командную драку (`teamfights[].players[]`)."""

    deaths: int = 0
    buybacks: int = 0
    damage: int = 0
    healing: int = 0
    gold_delta: int = 0
    xp_delta: int = 0
    ability_uses: dict[str, int] = Field(default_factory=dict)
    item_uses: dict[str, int] = Field(default_factory=dict)
    killed: dict[str, int] = Field(default_factory=dict)


class Teamfight(OpenDotaModel):
    """Командная драка из `teamfights`."""

    start: int = 0
    end: int = 0
    last_death: int = 0
    deaths: int = 0
    players: list[TeamfightPlayer] = Field(default_factory=list)


class ChatEvent(OpenDotaModel):
    """Сообщение чата/колеса чата из `chat`."""

    time: int = 0
    type: str = "chat"
    key: str = ""
    slot: int | None = None
    player_slot: int | None = None


class LeagueInfo(OpenDotaModel):
    """Турнир матча (`league`)."""

    leagueid: int | None = None
    name: str = ""
    tier: str | None = None


class MatchPlayer(OpenDotaModel):
    """Игрок в детальной сводке матча `GET /matches/{id}`."""

    account_id: int | None = None
    player_slot: int = 0
    hero_id: int = 0
    personaname: str = "Anonymous"
    name: str | None = None
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    net_worth: int = 0
    total_gold: int = 0
    total_xp: int = 0
    gold: int = 0
    gold_spent: int = 0
    gold_per_min: int = 0
    xp_per_min: int = 0
    last_hits: int = 0
    denies: int = 0
    level: int = 0
    actions_per_min: int | None = None
    hero_damage: int | None = None
    tower_damage: int | None = None
    hero_healing: int | None = None
    damage_taken: dict[str, float] | None = None
    obs_placed: int | None = None
    sen_placed: int | None = None
    observers_placed: int | None = None
    observer_uses: int | None = None
    sentry_uses: int | None = None
    camps_stacked: int | None = None
    creeps_stacked: int | None = None
    runes: dict[str, int] | None = None
    lane: int | None = None
    lane_role: int | None = None
    lane_efficiency_pct: float | None = None
    is_roaming: bool | None = None
    teamfight_participation: float | None = None
    stuns: float | None = None
    buyback_count: int | None = None
    kill_streaks: dict[str, int] | None = None
    multi_kills: dict[str, int] | None = None
    roshan_kills: int | None = None
    tower_kills: int | None = None
    firstblood_claimed: int | None = None
    aghanims_scepter: int | None = None
    aghanims_shard: int | None = None
    moonshard: int | None = None
    pings: int | None = None
    kills_per_min: float | None = None
    max_hero_hit: dict[str, Any] | None = None
    item_0: int = 0
    item_1: int = 0
    item_2: int = 0
    item_3: int = 0
    item_4: int = 0
    item_5: int = 0
    backpack_0: int = 0
    backpack_1: int = 0
    backpack_2: int = 0
    item_neutral: int = 0
    item_neutral2: int | None = None
    ability_upgrades_arr: list[int] | None = None
    neutral_item_history: list[dict[str, Any]] | None = None
    randomed: bool | None = None
    rank_tier: int | None = None
    party_size: int | None = None
    leaver_status: int | None = None

    @property
    def is_radiant(self) -> bool:
        return (self.player_slot & 128) == 0

    @property
    def kda(self) -> float:
        return (self.kills + self.assists) / max(1, self.deaths)


class MatchDetail(OpenDotaModel):
    """Ответ `GET /matches/{match_id}` со всеми основными данными OpenDota."""

    match_id: int
    radiant_win: bool | None = None
    duration: int = 0
    game_mode: int = 0
    lobby_type: int = 0
    radiant_score: int = 0
    dire_score: int = 0
    start_time: int = 0
    patch: int | None = None
    region: int | None = None
    radiant_name: str | None = None
    dire_name: str | None = None
    players: list[MatchPlayer] = Field(default_factory=list)
    first_blood_time: int | None = None
    human_players: int | None = None
    engine: int | None = None
    pre_game_duration: int | None = None
    radiant_team_id: int | None = None
    dire_team_id: int | None = None
    league: LeagueInfo | None = None
    series_id: int | None = None
    series_type: int | None = None
    comeback: int | None = None
    stomp: int | None = None
    radiant_gold_adv: list[int] | None = None
    radiant_xp_adv: list[int] | None = None
    picks_bans: list[PickBan] | None = None
    objectives: list[Objective] | None = None
    teamfights: list[Teamfight] | None = None
    chat: list[ChatEvent] | None = None
    draft_timings: list[dict[str, Any]] | None = None
    pauses: list[dict[str, Any]] | None = None
    cluster: int | None = None
    version: int | None = None
    replay_url: str | None = None
    radiant_team_complete: int | None = None
    dire_team_complete: int | None = None

    @property
    def winning_side(self) -> str:
        if self.radiant_win is None:
            return "неизвестно"
        return "Radiant" if self.radiant_win else "Dire"


class SearchResult(OpenDotaModel):
    """Результат `GET /search?q=...`."""

    account_id: int
    personaname: str = ""
    similarity: float | None = None


class ConstantItem(OpenDotaModel):
    """Предмет из `GET /constants/items`."""

    id: int
    dname: str = ""
    cost: int | None = None
    behavior: object | None = None

    @property
    def display_name(self) -> str:
        return self.dname or f"Item #{self.id}"
