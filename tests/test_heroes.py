"""Тесты поиска героев по имени/алиасу/ID."""

from __future__ import annotations

import pytest

from models.opendota import Hero
from utils.errors import HeroResolutionError
from utils.heroes import resolve_hero, resolve_hero_list

HEROES = [
    Hero(id=1, name="npc_dota_hero_antimage", localized_name="Anti-Mage", primary_attr="agi"),
    Hero(id=2, name="npc_dota_hero_axe", localized_name="Axe", primary_attr="str"),
    Hero(id=11, name="npc_dota_hero_nevermore", localized_name="Shadow Fiend", primary_attr="agi"),
    Hero(id=39, name="npc_dota_hero_queenofpain", localized_name="Queen of Pain", primary_attr="int"),
    Hero(id=44, name="npc_dota_hero_phantom_assassin", localized_name="Phantom Assassin", primary_attr="agi"),
    Hero(id=53, name="npc_dota_hero_phantom_lancer", localized_name="Phantom Lancer", primary_attr="agi"),
    Hero(id=5, name="npc_dota_hero_crystal_maiden", localized_name="Crystal Maiden", primary_attr="int"),
]


@pytest.mark.parametrize(
    ("query", "expected_id"),
    [
        ("Axe", 2),
        ("axe", 2),
        ("  AXE  ", 2),
        ("anti-mage", 1),
        ("Anti Mage", 1),
        ("anti_mage", 1),
        ("am", 1),
        ("AM", 1),
        ("sf", 11),
        ("nevermore", 11),
        ("Shadow Fiend", 11),
        ("npc_dota_hero_nevermore", 11),
        ("qop", 39),
        ("Queen of Pain", 39),
        ("cm", 5),
        ("crystal maiden", 5),
        ("phantom assassin", 44),
        ("assassin phantom", 44),
        ("2", 2),
    ],
)
def test_resolve_exact_aliases_and_reorder(query: str, expected_id: int) -> None:
    assert resolve_hero(query, HEROES).id == expected_id


def test_ambiguous_prefix_raises() -> None:
    with pytest.raises(HeroResolutionError) as exc_info:
        resolve_hero("phantom", HEROES)
    assert "неоднозначно" in str(exc_info.value).lower()


def test_unique_prefix_works() -> None:
    assert resolve_hero("crys", HEROES).id == 5
    assert resolve_hero("queen", HEROES).id == 39


def test_unknown_and_bad_input_raise() -> None:
    for query in ("", "   ", "unknown hero", "999"):
        with pytest.raises(HeroResolutionError):
            resolve_hero(query, HEROES)


def test_empty_catalog_raises() -> None:
    with pytest.raises(HeroResolutionError):
        resolve_hero("Axe", [])


def test_resolve_list_separators_and_dedupe() -> None:
    heroes = resolve_hero_list("axe, sf; qop / anti-mage, axe", HEROES)
    assert [h.id for h in heroes] == [2, 11, 39, 1]


def test_resolve_list_greedy_without_separators() -> None:
    heroes = resolve_hero_list("axe phantom assassin crystal maiden", HEROES)
    assert [h.id for h in heroes] == [2, 44, 5]


def test_resolve_list_single_chunk_comma_inside_name() -> None:
    # Запятая внутри имени («Queen of Pain» её не содержит) не ломает разбор.
    heroes = resolve_hero_list("Queen of Pain, Axe", HEROES)
    assert [h.id for h in heroes] == [39, 2]


def test_resolve_list_max_picks() -> None:
    with pytest.raises(HeroResolutionError):
        resolve_hero_list("axe, sf, qop", HEROES, max_picks=2)
    heroes = resolve_hero_list("axe, sf, qop", HEROES, max_picks=3)
    assert len(heroes) == 3


def test_resolve_list_empty_raises() -> None:
    with pytest.raises(HeroResolutionError):
        resolve_hero_list("  ", HEROES)
