"""Поиск героев Dota 2 по названию, алиасу или ID."""

from __future__ import annotations

import re
import unicodedata

from models.opendota import Hero
from utils.errors import HeroResolutionError

_RAW_HERO_ALIASES: dict[str, str] = {
    "am": "Anti-Mage",
    "anti": "Anti-Mage",
    "sf": "Shadow Fiend",
    "nevermore": "Shadow Fiend",
    "qop": "Queen of Pain",
    "wk": "Wraith King",
    "lc": "Legion Commander",
    "cm": "Crystal Maiden",
    "wd": "Witch Doctor",
    "pl": "Phantom Lancer",
    "pa": "Phantom Assassin",
    "mortred": "Phantom Assassin",
    "ta": "Templar Assassin",
    "lanaya": "Templar Assassin",
    "drow": "Drow Ranger",
    "dr": "Drow Ranger",
    "omni": "Omniknight",
    "potm": "Mirana",
    "mirana": "Mirana",
    "furion": "Nature's Prophet",
    "np": "Nature's Prophet",
    "prophet": "Nature's Prophet",
    "ss": "Storm Spirit",
    "storm": "Storm Spirit",
    "sb": "Spirit Breaker",
    "bara": "Spirit Breaker",
    "sk": "Sand King",
    "ck": "Chaos Knight",
    "dk": "Dragon Knight",
    "es": "Earthshaker",
    "shaker": "Earthshaker",
    "et": "Elder Titan",
    "aw": "Arc Warden",
    "mk": "Monkey King",
    "jug": "Juggernaut",
    "jugg": "Juggernaut",
    "ns": "Night Stalker",
    "od": "Outworld Destroyer",
    "bs": "Bloodseeker",
    "bh": "Bounty Hunter",
    "bounty": "Bounty Hunter",
    "cw": "Clockwerk",
    "clock": "Clockwerk",
    "ww": "Winter Wyvern",
    "wisp": "Io",
    "gyro": "Gyrocopter",
    "timber": "Timbersaw",
    "necro": "Necrophos",
    "treant": "Treant Protector",
    "venge": "Vengeful Spirit",
    "vs": "Vengeful Spirit",
    "abba": "Abaddon",
    "magnataur": "Magnus",
    "crix": "Dark Willow",
    "willow": "Dark Willow",
    "mk": "Monkey King",
    "dazzle": "Dazzle",
    "rubick": "Rubick",
    "rubik": "Rubick",
    "sky": "Skywrath Mage",
    "skywrath": "Skywrath Mage",
    "arc": "Arc Warden",
    "void": "Faceless Void",
    "fv": "Faceless Void",
    "tusk": "Tusk",
    "pudge": "Pudge",
    "butcher": "Pudge",
    "invoker": "Invoker",
    "invok": "Invoker",
    "kunkka": "Kunkka",
    "centaur": "Centaur Warrunner",
    "cwarrunner": "Centaur Warrunner",
    "doom": "Doom",
    "enigma": "Enigma",
    "medusa": "Medusa",
    "dusa": "Medusa",
    "tide": "Tidehunter",
    "th": "Tidehunter",
    "undying": "Undying",
    "und": "Undying",
    "ursa": "Ursa",
    "viper": "Viper",
    "weaver": "Weaver",
    "nyx": "Nyx Assassin",
    "nyxassassin": "Nyx Assassin",
    "nyxassasin": "Nyx Assassin",
    "necrolyte": "Necrophos",
    "lifestealer": "Lifestealer",
    "ls": "Lifestealer",
    "naix": "Lifestealer",
    "leshrac": "Leshrac",
    "lesh": "Leshrac",
    "ogre": "Ogre Magi",
    "ogremagi": "Ogre Magi",
    "jakiro": "Jakiro",
    "jak": "Jakiro",
    "shadowdemon": "Shadow Demon",
    "sd": "Shadow Demon",
    "shadowshaman": "Shadow Shaman",
    "sshaman": "Shadow Shaman",
    "rhasta": "Shadow Shaman",
    "disruptor": "Disruptor",
    "distruptor": "Disruptor",
    "oracle": "Oracle",
    "elder": "Elder Titan",
    "elder_titan": "Elder Titan",
    "primal": "Primal Beast",
    "pb": "Primal Beast",
    "dawn": "Dawnbreaker",
    "dawnbreaker": "Dawnbreaker",
    "marci": "Marci",
    "muerta": "Muerta",
    "ringmaster": "Ringmaster",
    "kez": "Kez",
    "bane": "Bane",
    "batrider": "Batrider",
    "bat": "Batrider",
    "beastmaster": "Beastmaster",
    "bm": "Beastmaster",
    "brew": "Brewmaster",
    "brewmaster": "Brewmaster",
    "brood": "Broodmother",
    "broodmother": "Broodmother",
    "chen": "Chen",
    "clinkz": "Clinkz",
    "darkseer": "Dark Seer",
    "dark seer": "Dark Seer",
    "ds": "Dark Seer",
    "enchantress": "Enchantress",
    "enchant": "Enchantress",
    "grim": "Grimstroke",
    "grimstroke": "Grimstroke",
    "hoodwink": "Hoodwink",
    "huskar": "Huskar",
    "husk": "Huskar",
    "keeper": "Keeper of the Light",
    "kotl": "Keeper of the Light",
    "keeper of the light": "Keeper of the Light",
    "leshrac": "Leshrac",
    "lone": "Lone Druid",
    "lone druid": "Lone Druid",
    "luna": "Luna",
    "lycan": "Lycan",
    "meepo": "Meepo",
    "monkey": "Monkey King",
    "morph": "Morphling",
    "morphling": "Morphling",
    "naga": "Naga Siren",
    "nagasiren": "Naga Siren",
    "pangolier": "Pangolier",
    "pang": "Pangolier",
    "phoenix": "Phoenix",
    "phoenix": "Phoenix",
    "puck": "Puck",
    "pugna": "Pugna",
    "razor": "Razor",
    "riki": "Riki",
    "rikimaru": "Riki",
    "sandking": "Sand King",
    "snapfire": "Snapfire",
    "snap": "Snapfire",
    "sniper": "Sniper",
    "spectre": "Spectre",
    "spec": "Spectre",
    "spiritbreaker": "Spirit Breaker",
    "sven": "Sven",
    "techies": "Techies",
    "terrorblade": "Terrorblade",
    "tb": "Terrorblade",
    "tidehunter": "Tidehunter",
    "tiny": "Tiny",
    "tinker": "Tinker",
    "troll": "Troll Warlord",
    "trollwarlord": "Troll Warlord",
    "undying": "Undying",
    "venomancer": "Venomancer",
    "veno": "Venomancer",
    "viper": "Viper",
    "visage": "Visage",
    "warlock": "Warlock",
    "windranger": "Windranger",
    "wind": "Windranger",
    "wr": "Windranger",
    "winter": "Winter Wyvern",
    "witchdoctor": "Witch Doctor",
    "zeus": "Zeus",
}


def normalize_hero_key(value: str) -> str:
    """Нормализует имя героя: ASCII, lower-case, только буквы и цифры."""
    normalized = unicodedata.normalize("NFKD", value)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "", ascii_text.lower())


HERO_ALIASES: dict[str, str] = {
    normalize_hero_key(alias): normalize_hero_key(target)
    for alias, target in _RAW_HERO_ALIASES.items()
}


def _hero_keys(hero: Hero) -> set[str]:
    keys = {normalize_hero_key(hero.localized_name)}
    keys.add(normalize_hero_key(hero.name))
    short_name = hero.name.removeprefix("npc_dota_hero_")
    keys.add(normalize_hero_key(short_name))
    keys.discard("")
    return keys


def _hero_name_tokens(hero: Hero) -> set[str]:
    words = re.findall(r"[A-Za-z0-9']+", hero.localized_name)
    tokens = {normalize_hero_key(word) for word in words}
    tokens.discard("")
    return tokens


def _candidate_names(heroes: list[Hero]) -> str:
    names = sorted({hero.display_name for hero in heroes})
    shown = ", ".join(names[:6])
    if len(names) > 6:
        shown += f" и ещё {len(names) - 6}"
    return shown


def resolve_hero(query: str, heroes: list[Hero]) -> Hero:
    """Находит героя по ID, имени, внутреннему имени или алиасу.

    Поиск регистронезависимый; допускаются уникальные префиксы и перестановка
    слов («assassin phantom»).
    """
    if not heroes:
        raise HeroResolutionError("Список героев пуст — не могу выполнить поиск.")
    raw = (query or "").strip()
    if not raw:
        raise HeroResolutionError("Укажите имя героя, например `Axe` или `Queen of Pain`.")

    if raw.isdigit():
        hero_id = int(raw)
        for hero in heroes:
            if hero.id == hero_id:
                return hero
        raise HeroResolutionError(f"Герой с ID `{hero_id}` не найден.")

    query_without_prefix = raw.lower().removeprefix("npc_dota_hero_")
    key = normalize_hero_key(query_without_prefix)
    if not key:
        raise HeroResolutionError(
            "Не удалось распознать имя героя. Используйте английское название из Dota 2."
        )

    # 1. Точное совпадение с именем / внутренним именем.
    for hero in heroes:
        if key in _hero_keys(hero):
            return hero

    # 2. Алиас (am, qop, furion, ...).
    alias_target = HERO_ALIASES.get(key)
    if alias_target:
        for hero in heroes:
            if alias_target in _hero_keys(hero):
                return hero

    # 3. Перестановка слов: «assassin phantom» -> Phantom Assassin.
    tokens = [
        normalize_hero_key(part)
        for part in re.findall(r"[A-Za-z0-9']+", query_without_prefix)
    ]
    tokens = [token for token in tokens if token]
    if len(tokens) > 1:
        token_matches = [
            hero for hero in heroes if all(token in _hero_name_tokens(hero) for token in tokens)
        ]
        if len(token_matches) == 1:
            return token_matches[0]
        if len(token_matches) > 1:
            raise HeroResolutionError(
                f"Название `{raw}` подходит нескольким героям: {_candidate_names(token_matches)}. "
                "Уточните имя."
            )

    # 4. Уникальный префикс (не короче 2 символов).
    if len(key) >= 2:
        prefix_matches = [
            hero
            for hero in heroes
            if any(
                candidate.startswith(key)
                for candidate in (
                    normalize_hero_key(hero.localized_name),
                    normalize_hero_key(hero.name.removeprefix("npc_dota_hero_")),
                )
            )
        ]
        if len(prefix_matches) == 1:
            return prefix_matches[0]
        if len(prefix_matches) > 1:
            raise HeroResolutionError(
                f"Название `{raw}` неоднозначно: {_candidate_names(prefix_matches)}. "
                "Напишите имя полностью."
            )

    raise HeroResolutionError(
        f"Герой `{raw}` не найден. Проверьте написание (например, `Axe`, `Queen of Pain`, `AM`)."
    )


def _greedy_resolve_chunk(chunk: str, heroes: list[Hero]) -> list[Hero]:
    """Разбирает слитный список героев: «axe lina crystal maiden»."""
    words = re.findall(r"[A-Za-z0-9']+", chunk)
    if not words:
        raise HeroResolutionError(f"Не удалось распознать героев в `{chunk}`.")
    result: list[Hero] = []
    index = 0
    while index < len(words):
        matched = False
        max_span = min(4, len(words) - index)
        for span in range(max_span, 0, -1):
            candidate = " ".join(words[index : index + span])
            try:
                hero = resolve_hero(candidate, heroes)
            except HeroResolutionError:
                continue
            result.append(hero)
            index += span
            matched = True
            break
        if not matched:
            remainder = " ".join(words[index:])
            # Повторный вызов даст точное сообщение (не найден / неоднозначен).
            resolve_hero(remainder, heroes)
            raise HeroResolutionError(
                f"Не удалось распознать героя в `{chunk}` рядом с `{remainder}`."
            )
    return result


def resolve_hero_list(
    raw: str,
    heroes: list[Hero],
    *,
    max_picks: int | None = None,
) -> list[Hero]:
    """Разбирает строку со списком героев через запятую/точку с запятой/слэш."""
    cleaned = (raw or "").strip()
    if not cleaned:
        raise HeroResolutionError("Укажите хотя бы одного героя, например `Axe, Lina`.")

    chunks = [part.strip() for part in re.split(r"[,;/\n]+", cleaned) if part.strip()]
    resolved: list[Hero] = []
    for chunk in chunks:
        try:
            resolved.append(resolve_hero(chunk, heroes))
        except HeroResolutionError:
            resolved.extend(_greedy_resolve_chunk(chunk, heroes))

    unique: list[Hero] = []
    seen: set[int] = set()
    for hero in resolved:
        if hero.id not in seen:
            seen.add(hero.id)
            unique.append(hero)

    if max_picks is not None and len(unique) > max_picks:
        raise HeroResolutionError(
            f"Указано {len(unique)} героев, а поддерживается не более {max_picks} пиков."
        )
    return unique
