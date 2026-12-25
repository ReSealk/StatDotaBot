"""Конфигурация и константы DotaBot.

Все значения, которые могут меняться между окружениями, читаются из переменных
окружения (`.env`). Константы поведения и таймингов собраны здесь, чтобы не
разбрасывать «магические» числа и строки по коду.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Общие константы
# ---------------------------------------------------------------------------

PROJECT_NAME = "DotaBot"
USER_AGENT = "DotaBot/1.0 (Discord Dota 2 assistant; public APIs only)"
DOTA2_APP_ID = 570

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_DATABASE_PATH = "data/dotabot.sqlite3"
DEFAULT_TIMEZONE = "Europe/Moscow"
DEFAULT_LOG_LEVEL = "INFO"

DEFAULT_OPENDOTA_BASE_URL = "https://api.opendota.com/api"
DEFAULT_STRATZ_BASE_URL = "https://api.stratz.com/api/v1"
DEFAULT_STEAM_API_BASE_URL = "https://api.steampowered.com"
DEFAULT_LLM_BASE_URL = "https://api.openai.com/v1"
DEFAULT_LLM_MODEL = "gpt-4o-mini"
DEFAULT_DOTA_PATCH_PAGE_URL = "https://www.dota2.com/patches/{version}"
DOTA_PATCHES_PAGE_URL = "https://www.dota2.com/patches"

# HTTP / retry
DEFAULT_REQUEST_TIMEOUT_SECONDS = 15.0
DEFAULT_HTTP_MAX_ATTEMPTS = 4
DEFAULT_BACKOFF_BASE_SECONDS = 1.0
DEFAULT_BACKOFF_MAX_SECONDS = 8.0
RATE_LIMIT_WINDOW_SECONDS = 60.0
RETRY_AFTER_DEFAULT_SECONDS = 1.0
MAX_RETRY_WAIT_SECONDS = 60.0
RETRYABLE_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})

# Rate limits (значения по умолчанию; заголовки X-Rate-Limit-* имеют приоритет)
DEFAULT_OPENDOTA_RPM_FREE = 60
DEFAULT_OPENDOTA_DAILY_FREE = 2000
DEFAULT_OPENDOTA_RPM_KEYED = 1200
DEFAULT_OPENDOTA_DAILY_KEYED = 50000
DEFAULT_STRATZ_RPM = 60
DEFAULT_STRATZ_DAILY_LIMIT = 10000
DEFAULT_STEAM_RPM = 120
DEFAULT_STEAM_DAILY_LIMIT = 100000
DEFAULT_LLM_RPM = 20
DEFAULT_LLM_DAILY_LIMIT = 1000

# Кэш (TTL в секундах; минимум для OpenDota — 5 минут)
CACHE_TTL_HEROES = 24 * 60 * 60
CACHE_TTL_CONSTANTS = 24 * 60 * 60
CACHE_TTL_PROFILE = 60 * 60
CACHE_TTL_PLAYER_MATCHES = 5 * 60
CACHE_TTL_MATCH_DETAIL = 15 * 60
CACHE_TTL_HERO_MATCHUPS = 30 * 60
CACHE_TTL_HERO_DURATIONS = 30 * 60
CACHE_TTL_ITEM_POPULARITY = 30 * 60
CACHE_TTL_SEARCH = 5 * 60

CACHE_KEY_HEROES = "opendota:heroes"
CACHE_KEY_ITEMS = "opendota:constants:items"

DOTA_PATCH_DATAFEED_URL = "https://www.dota2.com/datafeed/patchnotes"
DOTA_PATCH_DATAFEED_PATH = "/datafeed/patchnotes"
DOTA_PATCH_DATAFEED_RPM = 30
DOTA_PATCH_DATAFEED_DAILY_LIMIT = 5000
PATCH_HERO_SECTION_CHAR_LIMIT = 3400
PATCH_HERO_MAX_EMBEDS = 3
PATCH_SUMMARY_CHAR_LIMIT = 3500

# Steam / патчи
STEAM_ID64_BASE = 76561197960265728
PATCH_NEWS_COUNT = 20
PATCH_NEWS_FEEDNAME = "steam_community_announcements"
PATCH_NEWS_TAG = "patchnotes"
PATCH_NEWS_LOCALE = "english"
PATCH_LANGUAGE = "english"
PATCH_SOURCE_STEAM_NEWS = "steam_news"
DEFAULT_PATCH_CHECK_MINUTES = 1
PATCH_CHECK_SECONDS = 60
PATCH_HERO_TITLE_LIMIT = 256
PATCH_RAW_CONTENT_LIMIT = 1500
PATCH_LLM_INPUT_LIMIT = 6000
PATCH_FIELD_VALUE_LIMIT = 1024
PATCH_HERO_FIELD_LIMIT = 1000
PATCH_GENERAL_FIELD_LIMIT = 900

# LLM
LLM_MAX_TOKENS = 350
LLM_TEMPERATURE = 0.2
LLM_TIMEOUT_SECONDS = 25.0
LLM_PATCH_SYSTEM_PROMPT = (
    "Ты — редактор новостей Dota 2. Кратко пересказываешь изменения патча "
    "на русском языке: только факты из текста, без выдумок. Используй "
    "короткие пункты списка, сохраняй названия героев, предметов и чисел."
)
LLM_PATCH_USER_TEMPLATE = (
    "Патч: {version}\nЗаголовок новости: {title}\n\nТекст новости:\n{text}\n\n"
    "Сделай краткую сводку ключевых изменений (5–10 пунктов, до 1200 символов)."
)
LLM_SUMMARY_LIMIT = 3000

# Сборы на игру
DEFAULT_GAME_MIN_PLAYERS = 5
MIN_GAME_PLAYERS = 2
MAX_GAME_PLAYERS = 10
GAME_TITLE = "Сбор на Dota 2"
GAME_REMINDER_LOOP_SECONDS = 15
GAME_REMINDER_EARLY_SECONDS = 10 * 60
GAME_REMINDER_STALE_SECONDS = 30 * 60
GAME_BUTTON_JOIN = "game:join"
GAME_BUTTON_LEAVE = "game:leave"
GAME_BUTTON_START = "game:start"
GAME_BUTTON_CANCEL = "game:cancel"
GAME_CUSTOM_ID_PREFIX = "dota"
GAME_STATUS_LABELS: dict[str, str] = {
    "open": "Сбор открыт",
    "started": "Сбор стартовал",
    "cancelled": "Сбор отменён",
}

# Таймеры рун
TIMER_LOOP_SECONDS = 10
TIMER_RUNE_INTERVAL_SECONDS = 2 * 60
TIMER_REMINDER_LEAD_SECONDS = 15
TIMER_FIRST_DELAY_SECONDS = TIMER_RUNE_INTERVAL_SECONDS - TIMER_REMINDER_LEAD_SECONDS
TIMER_SKIP_STALE_SECONDS = 90
RUNE_WATER = "Water Rune"
RUNE_BOUNTY = "Bounty Rune"
RUNE_POWER = "Power Rune"
TIMER_WATER_MINUTES = (2, 4)
TIMER_BOUNTY_FIRST_MINUTE = 4
TIMER_BOUNTY_INTERVAL_MINUTES = 4
TIMER_POWER_FIRST_MINUTE = 6
TIMER_POWER_INTERVAL_MINUTES = 2
TIMER_REMINDER_CLOCK_FORMAT = "{minutes}:00"
TIMER_REMINDER_TEMPLATE = "⏳ Через 15 секунд — **{clock}**: {runes}"
TIMER_REMINDER_EMBED_TITLE = "Напоминание о рунах"
TIMER_SHOW_TITLE = "⏱️ Таймеры Dota 2"
TIMER_SHOW_FOOTER = (
    "Текстовые подсказки, а не GSI-оверлей: бот не читает память и ввод игры. "
    "Напоминания приходят за 15 секунд до рун каждые 2 минуты."
)
TIMER_SCHEDULE_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Руны",
        (
            "`0:00` — 4 Bounty Rune (стартовые)",
            "`2:00` — Water Rune",
            "`4:00` — Water Rune + Bounty Rune",
            "`6:00` — первый Power Rune, далее каждые 2 минуты (6:00, 8:00, 10:00…)",
            "Bounty Rune — каждые 4 минуты, начиная с 4:00 (4:00, 8:00, 12:00…)",
        ),
    ),
    (
        "Нейтралы и стаки",
        (
            "`1:00` — первые нейтральные крипы, далее каждую минуту",
            "`XX:53–XX:55` — окно стаков лагерей",
        ),
    ),
    (
        "Остальные таймеры",
        (
            "`7:00` — Shrine of Wisdom (первое использование; кулдаун 7:00 после сбора)",
            "Lotus Pool — лотосы каждые 3:00 (6 шт. за 18:00)",
            "`15:00` — первый Tormentor (респавн через 10:00 после убийства)",
            "Roshan — доступен с 0:00; первое перемещение между ямами в 15:00; "
            "респавн 8–11 / 7–10 / 6–9 / 5–8 мин",
            "Aegis — 5:00 после подбора (4:00 в Turbo)",
        ),
    ),
)

# Статистика / драфт / предметы
MAX_RECENT_MATCHES = 20
DEFAULT_RECENT_MATCHES = 20
DEFAULT_HERO_STATS_MATCHES = 20
TOP_HEROES_LIMIT = 3
MIN_HERO_MATCHUP_GAMES = 20
DRAFT_MAX_PICKS = 5
DRAFT_COUNTERS_PER_ENEMY = 3
DRAFT_MIN_MATCHUP_GAMES = 30
DRAFT_TOP_OVERALL = 5
DRAFT_TOP_MATCHUPS_TO_SKIP = 0
ITEM_POPULARITY_LIMIT = 6
ITEM_CANDIDATE_LIMIT = 120
ITEMS_TOP_PLAYERS = 3

# Пресеты ситуаций для /item: ключевые слова -> подстроки названий предметов (lowercase)
ITEM_SITUATION_PRESETS: dict[str, tuple[str, ...]] = {
    "magic_resist": (
        "black king bar",
        "pipe of insight",
        "eternal shroud",
        "glimmer cape",
        "hood of defiance",
        "mage slayer",
        "lotus orb",
        "infused raindrops",
        "cloak",
        "blade mail",
    ),
    "physical": (
        "ghost scepter",
        "blade mail",
        "heaven's halberd",
        "assault cuirass",
        "shiva's guard",
        "crimson guard",
        "solar crest",
        "butterfly",
        "platemail",
    ),
    "illusions": (
        "mjollnir",
        "maelstrom",
        "battle fury",
        "gleipnir",
        "shiva's guard",
        "crimson guard",
        "eye of skadi",
    ),
    "heal": (
        "spirit vessel",
        "shiva's guard",
        "eye of skadi",
        "urn of shadows",
    ),
    "disable": (
        "black king bar",
        "linken's sphere",
        "lotus orb",
        "aeon disk",
        "manta style",
        "sange and yasha",
    ),
    "initiation": (
        "blink dagger",
        "shadow blade",
        "silver edge",
        "smoke of deceit",
    ),
    "mobility": (
        "boots of travel",
        "phase boots",
        "blink dagger",
        "force staff",
        "hurricane pike",
    ),
    "mana": (
        "arcane boots",
        "aether lens",
        "kaya",
        "lotus orb",
        "magic wand",
        "scythe of vyse",
    ),
    "survival": (
        "black king bar",
        "aeon disk",
        "heart of tarrasque",
        "satanic",
        "butterfly",
        "linken's sphere",
    ),
    "push": (
        "maelstrom",
        "mjollnir",
        "desolator",
        "assault cuirass",
        "vladimir's offering",
        "radiance",
    ),
    "damage": (
        "daedalus",
        "bloodthorn",
        "crystalys",
        "mjollnir",
        "monkey king bar",
        "abyssal blade",
        "nullifier",
        "divine rapier",
        "skadi",
    ),
}

ITEM_SITUATION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "magic_resist": (
        "маг",
        "magic",
        "заклин",
        "против магии",
    ),
    "physical": (
        "физик",
        "physical",
        "атак",
        "правой кнопк",
    ),
    "illusions": ("иллюз", "illusion"),
    "heal": ("хил", "heal", "реген", "лечен", "восстановлен"),
    "disable": ("контрол", "control", "стан", "disable", "не дают каст"),
    "initiation": ("инициац", "initiat", "врыв", "открывашк", "blink"),
    "mobility": ("мобильн", "mobile", "скорост", "роум", "speed"),
    "mana": ("мана", "mana", "маной", "энерг"),
    "survival": ("выжив", "surviv", "живуч", "танк", "пережить"),
    "push": ("пуш", "push", "здания", "строен", "сплит"),
    "damage": ("урон", "дамаг", "damage", "dps", "крит", "crit"),
}

ITEM_STAGE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "start": ("старт", "start", "начал"),
    "early": ("ранн", "early", "лайн", "lane", "лёгк", "легк"),
    "mid": ("мид", "mid", "середин", "средн"),
    "late": ("позд", "лейт", "late", "фулл", "full"),
}

ITEM_PRESET_LABELS: dict[str, str] = {
    "magic_resist": "против магии",
    "physical": "против физического урона",
    "illusions": "против иллюзий",
    "heal": "против лечения/регена",
    "disable": "против контроля",
    "initiation": "инициация",
    "mobility": "мобильность",
    "mana": "мана",
    "survival": "выживаемость",
    "push": "пуш/здания",
    "damage": "урон",
}

ITEM_STAGE_LABELS: dict[str, str] = {
    "start": "старт",
    "early": "ранняя игра",
    "mid": "мид",
    "late": "лейт",
}

DEFAULT_ITEM_STAGES: tuple[str, ...] = ("mid", "late")

# Цвета Embed
EMBED_COLOR_INFO = 0x5865F2
EMBED_COLOR_SUCCESS = 0x57F287
EMBED_COLOR_WARNING = 0xFEE75C
EMBED_COLOR_ERROR = 0xED4245
EMBED_COLOR_DOTA = 0xC23B22
EMBED_COLOR_STATS = 0x3498DB
EMBED_COLOR_PATCH = 0x9B59B6
EMBED_COLOR_DRAFT = 0xE67E22
EMBED_COLOR_TIMERS = 0x1ABC9C

EMBED_FIELD_VALUE_LIMIT = 1024
EMBED_DESCRIPTION_LIMIT = 4096
EMBED_MAX_FIELDS = 25
MATCH_REPORT_TEXT_PAGE_LIMIT = 3800
RECENT_MATCHES_PER_EMBED = 10

# Расшифровки числовых кодов OpenDota для отчёта по матчу
GAME_MODE_LABELS: dict[int, str] = {
    0: "Unknown",
    1: "All Pick",
    2: "Captains Mode",
    3: "Random Draft",
    4: "Single Draft",
    5: "All Random",
    6: "Intro",
    7: "Diretide",
    8: "Reverse Captains Mode",
    9: "The Greeviling",
    10: "Tutorial",
    11: "Mid Only",
    12: "Least Played",
    13: "Limited Heroes",
    14: "Compendium Matchmaking",
    15: "Custom",
    16: "Captains Draft",
    17: "Balanced Draft",
    18: "Ability Draft",
    19: "Event",
    20: "All Random Deathmatch",
    21: "1v1 Mid",
    22: "All Draft",
    23: "Turbo",
    24: "Mutation",
    25: "Coaches",
}
LOBBY_TYPE_LABELS: dict[int, str] = {
    0: "Normal",
    1: "Practice",
    2: "Tournament",
    3: "Tutorial",
    4: "Co-op vs Bots",
    5: "Team Match",
    6: "Solo Queue",
    7: "Ranked",
    8: "1v1 Mid",
    9: "Battle Cup",
    12: "New Player",
}
REGION_LABELS: dict[int, str] = {
    1: "US West",
    2: "US East",
    3: "Europe",
    4: "Sweden",
    5: "Russia",
    6: "Finland",
    7: "Korea",
    8: "Stockholm",
    9: "Austria",
    10: "Brazil",
    11: "South Africa",
    12: "China",
    13: "Chile",
    14: "Peru",
    15: "India",
    16: "Spain",
}
LANE_ROLE_LABELS: dict[int, str] = {
    1: "Safe",
    2: "Mid",
    3: "Off",
    4: "Jungle",
}
RUNE_LABELS: dict[int, str] = {
    1: "Double Damage",
    2: "Haste",
    3: "Illusion",
    4: "Invisibility",
    5: "Regeneration",
    6: "Bounty",
    7: "Arcane",
    8: "Water",
}
DOTA_SIDE_RADIANT = "Radiant"
DOTA_SIDE_DIRE = "Dire"

# Сообщения об ошибках
MSG_GENERIC_ERROR = (
    "Что-то пошло не так при обработке команды. Ошибка записана в лог, "
    "попробуйте ещё раз чуть позже."
)
MSG_RATE_LIMIT = "Слишком много запросов к API. Попробуйте ещё раз через {seconds}."
MSG_API_UNAVAILABLE = (
    "Сервис {service} сейчас недоступен или ответил ошибкой. Попробуйте позже."
)

# ---------------------------------------------------------------------------
# Настройки окружения
# ---------------------------------------------------------------------------


def _env_value(env: Mapping[str, str], name: str) -> str | None:
    raw = env.get(name)
    if raw is None:
        return None
    value = raw.strip()
    return value or None


def _env_int(env: Mapping[str, str], name: str, default: int | None) -> int | None:
    raw = _env_value(env, name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Переменная окружения {name} должна быть целым числом") from exc


def _env_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = _env_value(env, name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"Переменная окружения {name} должна быть числом") from exc


def _env_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = _env_value(env, name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "y", "on", "да"}


def _resolve_database_path(raw: str) -> Path:
    """Относительный путь к SQLite считается от корня проекта, а не от CWD.

    Без этого запуск из подкаталога (например, `bot/`) создаёт отдельную
    пустую базу, и сохранённые регистрации «теряются».
    """
    path = Path(raw).expanduser()
    if path.is_absolute():
        return path
    return PROJECT_ROOT / path


@dataclass(frozen=True, slots=True)
class Settings:
    """Типизированные настройки приложения."""

    discord_token: str = ""
    opendota_api_key: str | None = None
    stratz_token: str | None = None
    patch_channel_id: int | None = None
    admin_role_id: int | None = None
    admin_user_id: int | None = None

    llm_api_key: str | None = None
    llm_base_url: str = DEFAULT_LLM_BASE_URL
    llm_model: str = DEFAULT_LLM_MODEL
    steam_api_key: str | None = None
    discord_guild_id: int | None = None

    database_path: Path = Path(DEFAULT_DATABASE_PATH)
    timezone: str = DEFAULT_TIMEZONE
    log_level: str = DEFAULT_LOG_LEVEL

    opendota_base_url: str = DEFAULT_OPENDOTA_BASE_URL
    stratz_base_url: str = DEFAULT_STRATZ_BASE_URL
    steam_api_base_url: str = DEFAULT_STEAM_API_BASE_URL

    opendota_rpm: int = DEFAULT_OPENDOTA_RPM_FREE
    opendota_daily_limit: int = DEFAULT_OPENDOTA_DAILY_FREE
    stratz_rpm: int = DEFAULT_STRATZ_RPM
    stratz_daily_limit: int = DEFAULT_STRATZ_DAILY_LIMIT
    steam_rpm: int = DEFAULT_STEAM_RPM
    steam_daily_limit: int = DEFAULT_STEAM_DAILY_LIMIT
    llm_rpm: int = DEFAULT_LLM_RPM
    llm_daily_limit: int = DEFAULT_LLM_DAILY_LIMIT

    request_timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS
    http_max_attempts: int = DEFAULT_HTTP_MAX_ATTEMPTS
    backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS
    backoff_max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS

    patch_check_seconds: int = PATCH_CHECK_SECONDS
    patch_notify_on_first_run: bool = False

    @property
    def tzinfo(self) -> ZoneInfo:
        """Часовой пояс для парсинга времени и отображения дат."""
        return ZoneInfo(self.timezone)

    def validate(self) -> None:
        """Проверяет обязательные настройки перед запуском бота."""
        if not self.discord_token:
            raise ValueError("DISCORD_TOKEN не задан. Заполните .env или переменные окружения.")
        self.tzinfo  # noqa: B018 - ранняя проверка корректности часового пояса
        if self.patch_channel_id is not None and self.patch_channel_id <= 0:
            raise ValueError("PATCH_CHANNEL_ID должен быть положительным числом или пустым")
        if self.admin_role_id is not None and self.admin_role_id <= 0:
            raise ValueError("ADMIN_ROLE_ID должен быть положительным числом или пустым")
        if self.admin_user_id is not None and self.admin_user_id <= 0:
            raise ValueError("ADMIN_USER_ID должен быть положительным числом или пустым")

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        load_env_file: bool = True,
    ) -> "Settings":
        """Создаёт настройки из окружения (при необходимости подхватывая `.env`)."""
        if env is None:
            if load_env_file:
                load_dotenv(PROJECT_ROOT / ".env")
            env = os.environ

        opendota_key = _env_value(env, "OPENDOTA_API_KEY")
        default_rpm = DEFAULT_OPENDOTA_RPM_KEYED if opendota_key else DEFAULT_OPENDOTA_RPM_FREE
        default_daily = (
            DEFAULT_OPENDOTA_DAILY_KEYED if opendota_key else DEFAULT_OPENDOTA_DAILY_FREE
        )

        timezone_name = _env_value(env, "TIMEZONE") or DEFAULT_TIMEZONE
        try:
            ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Неизвестный часовой пояс TIMEZONE={timezone_name!r}") from exc

        settings = cls(
            discord_token=_env_value(env, "DISCORD_TOKEN") or "",
            opendota_api_key=opendota_key,
            stratz_token=_env_value(env, "STRATZ_TOKEN"),
            patch_channel_id=_env_int(env, "PATCH_CHANNEL_ID", None),
            admin_role_id=_env_int(env, "ADMIN_ROLE_ID", None),
            admin_user_id=_env_int(env, "ADMIN_USER_ID", None),
            llm_api_key=_env_value(env, "LLM_API_KEY"),
            llm_base_url=(_env_value(env, "LLM_BASE_URL") or DEFAULT_LLM_BASE_URL).rstrip("/"),
            llm_model=_env_value(env, "LLM_MODEL") or DEFAULT_LLM_MODEL,
            steam_api_key=_env_value(env, "STEAM_API_KEY"),
            discord_guild_id=_env_int(env, "DISCORD_GUILD_ID", None),
            database_path=_resolve_database_path(
                _env_value(env, "DATABASE_PATH") or DEFAULT_DATABASE_PATH
            ),
            timezone=timezone_name,
            log_level=(_env_value(env, "LOG_LEVEL") or DEFAULT_LOG_LEVEL).upper(),
            opendota_base_url=(
                _env_value(env, "OPENDOTA_BASE_URL") or DEFAULT_OPENDOTA_BASE_URL
            ).rstrip("/"),
            stratz_base_url=(_env_value(env, "STRATZ_BASE_URL") or DEFAULT_STRATZ_BASE_URL).rstrip("/"),
            steam_api_base_url=(
                _env_value(env, "STEAM_API_BASE_URL") or DEFAULT_STEAM_API_BASE_URL
            ).rstrip("/"),
            opendota_rpm=_env_int(env, "OPENDOTA_RPM", default_rpm) or default_rpm,
            opendota_daily_limit=(
                _env_int(env, "OPENDOTA_DAILY_LIMIT", default_daily) or default_daily
            ),
            stratz_rpm=_env_int(env, "STRATZ_RPM", DEFAULT_STRATZ_RPM) or DEFAULT_STRATZ_RPM,
            stratz_daily_limit=(
                _env_int(env, "STRATZ_DAILY_LIMIT", DEFAULT_STRATZ_DAILY_LIMIT)
                or DEFAULT_STRATZ_DAILY_LIMIT
            ),
            steam_rpm=_env_int(env, "STEAM_RPM", DEFAULT_STEAM_RPM) or DEFAULT_STEAM_RPM,
            steam_daily_limit=(
                _env_int(env, "STEAM_DAILY_LIMIT", DEFAULT_STEAM_DAILY_LIMIT)
                or DEFAULT_STEAM_DAILY_LIMIT
            ),
            llm_rpm=_env_int(env, "LLM_RPM", DEFAULT_LLM_RPM) or DEFAULT_LLM_RPM,
            llm_daily_limit=(
                _env_int(env, "LLM_DAILY_LIMIT", DEFAULT_LLM_DAILY_LIMIT)
                or DEFAULT_LLM_DAILY_LIMIT
            ),
            request_timeout_seconds=_env_float(
                env, "REQUEST_TIMEOUT_SECONDS", DEFAULT_REQUEST_TIMEOUT_SECONDS
            ),
            http_max_attempts=_env_int(env, "HTTP_MAX_ATTEMPTS", DEFAULT_HTTP_MAX_ATTEMPTS) or 1,
            backoff_base_seconds=_env_float(
                env, "BACKOFF_BASE_SECONDS", DEFAULT_BACKOFF_BASE_SECONDS
            ),
            backoff_max_seconds=_env_float(
                env, "BACKOFF_MAX_SECONDS", DEFAULT_BACKOFF_MAX_SECONDS
            ),
            patch_check_seconds=_env_int(env, "PATCH_CHECK_SECONDS", PATCH_CHECK_SECONDS)
            or PATCH_CHECK_SECONDS,
            patch_notify_on_first_run=_env_bool(env, "PATCH_NOTIFY_ON_FIRST_RUN", False),
        )
        return settings
