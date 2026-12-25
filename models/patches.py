"""Модели патчей и разобранных изменений героев из datafeed Dota 2."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from config import PATCH_SOURCE_STEAM_NEWS


class SteamNewsItem(BaseModel):
    """Новость Dota 2 из Steam News API (`ISteamNews/GetNewsForApp`)."""

    model_config = ConfigDict(extra="ignore")

    gid: str
    title: str
    url: str
    contents: str = ""
    date: int = 0
    feedname: str = ""
    feedlabel: str = ""
    author: str = ""
    is_external_url: bool = False
    tags: list[str] = Field(default_factory=list)

    @field_validator("tags", mode="before")
    @classmethod
    def _none_tags_to_empty(cls, value: object) -> object:
        return [] if value is None else value

    @field_validator("gid", mode="before")
    @classmethod
    def _gid_to_str(cls, value: object) -> object:
        return str(value)


class SteamAppNews(BaseModel):
    """Блок `appnews` ответа Steam News API."""

    model_config = ConfigDict(extra="ignore")

    appid: int = 0
    newsitems: list[SteamNewsItem] = Field(default_factory=list)
    count: int = 0


class SteamNewsResponse(BaseModel):
    """Корневой ответ Steam News API."""

    model_config = ConfigDict(extra="ignore")

    appnews: SteamAppNews


class PatchState(BaseModel):
    """Сохранённое состояние последнего обработанного патча."""

    model_config = ConfigDict(from_attributes=True)

    source: str = PATCH_SOURCE_STEAM_NEWS
    external_id: str
    version: str | None = None
    title: str
    url: str
    published_at: datetime
    content_hash: str
    summary: str | None = None
    raw_content: str = ""
    datafeed_json: str | None = None
    updated_at: datetime


class AbilityChange(BaseModel):
    """Изменения способности героя."""

    ability_id: int
    notes: list[str] = Field(default_factory=list)


class SubsectionChanges(BaseModel):
    """Изменения внутри фасета/подраздела героя."""

    title: str
    general_notes: list[str] = Field(default_factory=list)
    talent_notes: list[str] = Field(default_factory=list)
    abilities: list[AbilityChange] = Field(default_factory=list)


class HeroPatchChanges(BaseModel):
    """Все изменения конкретного героя в патче."""

    hero_id: int
    hero_notes: list[str] = Field(default_factory=list)
    talent_notes: list[str] = Field(default_factory=list)
    abilities: list[AbilityChange] = Field(default_factory=list)
    subsections: list[SubsectionChanges] = Field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (
            self.hero_notes
            or self.talent_notes
            or self.abilities
            or self.subsections
        )
