"""SQL-схема базы данных (SQLite)."""

from __future__ import annotations

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS registrations (
    guild_id          INTEGER NOT NULL,
    discord_user_id   INTEGER NOT NULL,
    steam_account_id  INTEGER NOT NULL,
    persona_name      TEXT    NOT NULL,
    steam_id64        TEXT,
    created_at        TEXT    NOT NULL,
    updated_at        TEXT    NOT NULL,
    PRIMARY KEY (guild_id, discord_user_id),
    UNIQUE (guild_id, steam_account_id)
);

CREATE TABLE IF NOT EXISTS games (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id        INTEGER NOT NULL,
    channel_id      INTEGER NOT NULL,
    message_id      INTEGER,
    host_id         INTEGER NOT NULL,
    title           TEXT    NOT NULL,
    scheduled_at    TEXT,
    min_players     INTEGER NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open', 'started', 'cancelled')),
    reminded_10m    INTEGER NOT NULL DEFAULT 0,
    reminded_start  INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_games_channel_status
    ON games (guild_id, channel_id, status);

CREATE UNIQUE INDEX IF NOT EXISTS idx_games_one_open_per_channel
    ON games (guild_id, channel_id) WHERE status = 'open';

CREATE TABLE IF NOT EXISTS game_participants (
    game_id   INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    joined_at TEXT    NOT NULL,
    PRIMARY KEY (game_id, user_id),
    FOREIGN KEY (game_id) REFERENCES games (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cache (
    cache_key  TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    expires_at REAL NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cache_expires ON cache (expires_at);

CREATE TABLE IF NOT EXISTS patch_state (
    source        TEXT PRIMARY KEY,
    external_id   TEXT NOT NULL,
    version       TEXT,
    title         TEXT NOT NULL,
    url           TEXT NOT NULL,
    published_at  TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    summary       TEXT,
    raw_content   TEXT NOT NULL DEFAULT '',
    datafeed_json TEXT,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS timer_channels (
    channel_id         INTEGER PRIMARY KEY,
    guild_id           INTEGER NOT NULL,
    subscribed_by      INTEGER NOT NULL,
    active             INTEGER NOT NULL DEFAULT 0,
    started_by         INTEGER,
    started_at         TEXT,
    next_reminder_at   TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_timer_active
    ON timer_channels (active, next_reminder_at);
"""

REQUIRED_TABLES = (
    "registrations",
    "games",
    "game_participants",
    "cache",
    "patch_state",
    "timer_channels",
)
