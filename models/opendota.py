"""Pydantic-схемы ответов OpenDota и общие игровые модели."""

from __future__ import annotations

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
    """Краткая информация о матче игрока из `GET /players/{id}/matches`."""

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


class MatchPlayer(OpenDotaModel):
    """Игрок в детальной сводке матча `GET /matches/{id}`."""

    account_id: int | None = None
    player_slot: int = 0
    hero_id: int = 0
    personaname: str = "Anonymous"
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    net_worth: int = 0
    gold_per_min: int = 0
    xp_per_min: int = 0
    last_hits: int = 0
    level: int = 0

    @property
    def is_radiant(self) -> bool:
        return (self.player_slot & 128) == 0

    @property
    def kda(self) -> float:
        return (self.kills + self.assists) / max(1, self.deaths)


class MatchDetail(OpenDotaModel):
    """Ответ `GET /matches/{match_id}` (только нужные поля)."""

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
