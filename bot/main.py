"""Точка входа DotaBot: инициализация сервисов, загрузка когов, синхронизация команд."""

from __future__ import annotations

import logging
import sys

import discord
from discord import app_commands
from discord.ext import commands

from bot.cogs import AssistantCog, GameCog, PatchesCog, StatsCog
from config import (
    MSG_API_UNAVAILABLE,
    MSG_GENERIC_ERROR,
    MSG_RATE_LIMIT,
    PROJECT_NAME,
    Settings,
)
from db.database import Database
from db.repositories import (
    CacheRepository,
    GameRepository,
    PatchRepository,
    RegistrationRepository,
    TimerRepository,
)
from services.catalog import HeroCatalog
from services.llm import LLMService
from services.opendota import OpenDotaService
from services.patches import PatchService
from services.stratz import StratzService
from services.steam import SteamService
from utils.embeds import error_embed
from utils.errors import ExternalAPIError, RateLimitExceeded, UserError
from utils.logging import setup_logging

logger = logging.getLogger(__name__)


class DotaBot(commands.Bot):
    """Discord-бот с сервисами DotaBot, доступными когам через атрибуты."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        )
        self.settings = settings
        self._ready_logged = False
        # В discord.py 2.x CommandTree.on_error по умолчанию только пишет
        # трейсбек в лог и не вызывает on_app_command_error на боте.
        self.tree.on_error = self.on_app_command_error
        # Инициализируются в setup_hook (позже нужны для close()).
        self.db: Database | None = None
        self.registrations: RegistrationRepository | None = None
        self.games: GameRepository | None = None
        self.cache: CacheRepository | None = None
        self.patches_repository: PatchRepository | None = None
        self.timers: TimerRepository | None = None
        self.opendota: OpenDotaService | None = None
        self.stratz: StratzService | None = None
        self.steam: SteamService | None = None
        self.llm: LLMService | None = None
        self.patch_service: PatchService | None = None
        self.catalog: HeroCatalog | None = None

    # ------------------------------------------------------------------
    # Запуск
    # ------------------------------------------------------------------

    async def setup_hook(self) -> None:
        setup_logging(self.settings.log_level)
        await self._init_services()
        await self.add_cog(GameCog(self))
        await self.add_cog(StatsCog(self))
        await self.add_cog(PatchesCog(self))
        await self.add_cog(AssistantCog(self))
        await self._sync_commands()

    async def _init_services(self) -> None:
        s = self.settings
        self.db = Database(s.database_path)
        await self.db.connect()
        self.registrations = RegistrationRepository(self.db)
        self.games = GameRepository(self.db)
        self.cache = CacheRepository(self.db)
        self.patches_repository = PatchRepository(self.db)
        self.timers = TimerRepository(self.db)

        self.opendota = OpenDotaService(
            base_url=s.opendota_base_url,
            api_key=s.opendota_api_key,
            cache=self.cache,
            requests_per_minute=s.opendota_rpm,
            requests_per_day=s.opendota_daily_limit,
            timeout_seconds=s.request_timeout_seconds,
            max_attempts=s.http_max_attempts,
            backoff_base=s.backoff_base_seconds,
            backoff_max=s.backoff_max_seconds,
        )
        self.stratz = StratzService(
            base_url=s.stratz_base_url,
            token=s.stratz_token,
            requests_per_minute=s.stratz_rpm,
            requests_per_day=s.stratz_daily_limit,
            timeout_seconds=min(s.request_timeout_seconds, 10.0),
            max_attempts=min(s.http_max_attempts, 2),
            backoff_base=s.backoff_base_seconds,
            backoff_max=s.backoff_max_seconds,
        )
        self.steam = SteamService(
            opendota=self.opendota,
            base_url=s.steam_api_base_url,
            api_key=s.steam_api_key,
            requests_per_minute=s.steam_rpm,
            requests_per_day=s.steam_daily_limit,
            timeout_seconds=s.request_timeout_seconds,
            max_attempts=s.http_max_attempts,
            backoff_base=s.backoff_base_seconds,
            backoff_max=s.backoff_max_seconds,
        )
        self.llm = LLMService(
            base_url=s.llm_base_url,
            api_key=s.llm_api_key,
            model=s.llm_model,
            requests_per_minute=s.llm_rpm,
            requests_per_day=s.llm_daily_limit,
            timeout_seconds=s.request_timeout_seconds,
            max_attempts=min(s.http_max_attempts, 2),
            backoff_base=s.backoff_base_seconds,
            backoff_max=s.backoff_max_seconds,
        )
        self.patch_service = PatchService(
            steam=self.steam,
            repository=self.patches_repository,
            llm=self.llm,
            notify_on_first_run=s.patch_notify_on_first_run,
            timeout_seconds=s.request_timeout_seconds,
            max_attempts=s.http_max_attempts,
            backoff_base=s.backoff_base_seconds,
            backoff_max=s.backoff_max_seconds,
        )
        self.catalog = HeroCatalog(self.opendota)

    async def _sync_commands(self) -> None:
        try:
            if self.settings.discord_guild_id:
                guild = discord.Object(id=self.settings.discord_guild_id)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                logger.info(
                    "Синхронизировано %d слэш-команд в гильдии %s",
                    len(synced),
                    self.settings.discord_guild_id,
                )
            else:
                synced = await self.tree.sync()
                logger.info("Синхронизировано %d глобальных слэш-команд", len(synced))
        except discord.HTTPException:
            logger.exception(
                "Не удалось синхронизировать слэш-команды. Проверьте права бота и DISCORD_GUILD_ID."
            )

    async def close(self) -> None:
        try:
            await super().close()
        finally:
            for attr in ("patch_service", "llm", "stratz", "steam", "opendota"):
                service = getattr(self, attr, None)
                if service is None:
                    continue
                try:
                    await service.close()
                except Exception:
                    logger.exception("Ошибка при закрытии сервиса %s", attr)
            if self.db is not None:
                try:
                    await self.db.close()
                except Exception:
                    logger.exception("Ошибка при закрытии базы данных")
                self.db = None

    # ------------------------------------------------------------------
    # События
    # ------------------------------------------------------------------

    async def on_ready(self) -> None:
        if self._ready_logged:
            return
        self._ready_logged = True
        assert self.user is not None
        logger.info(
            "%s запущен как %s (%s) · серверов: %d · гильдия для команд: %s",
            PROJECT_NAME,
            self.user,
            self.user.id,
            len(self.guilds),
            self.settings.discord_guild_id or "глобально",
        )

    async def on_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        """Глобальный обработчик ошибок слэш-команд: логирует трейсбек и отвечает Embed'ом."""
        original: BaseException = error
        depth = 0
        while depth < 5 and hasattr(original, "original"):
            nested = getattr(original, "original")
            if not isinstance(nested, BaseException) or nested is original:
                break
            original = nested
            depth += 1

        command_name = (
            interaction.command.qualified_name
            if interaction.command is not None
            else getattr(error, "command", None) and getattr(error.command, "qualified_name", "unknown")
        ) or "unknown"
        tb = (type(original), original, original.__traceback__)

        title = "Ошибка"
        if isinstance(original, UserError):
            logger.info("Команда /%s: ошибка пользователя: %s", command_name, original)
            message = str(original)
        elif isinstance(original, app_commands.CheckFailure):
            logger.info("Команда /%s: проверка не пройдена: %s", command_name, original)
            title = "Недоступно"
            message = "Команда недоступна в этом контексте (например, только на сервере)."
        elif isinstance(original, RateLimitExceeded):
            logger.warning("Команда /%s: лимит запросов: %s", command_name, original, exc_info=tb)
            seconds = max(1, int(original.retry_after + 0.999))
            if seconds >= 60:
                minutes = (seconds + 59) // 60
                retry_human = f"{minutes} мин."
            else:
                retry_human = f"{seconds} сек."
            message = MSG_RATE_LIMIT.format(seconds=retry_human)
            title = "Слишком много запросов"
        elif isinstance(original, ExternalAPIError):
            logger.warning("Команда /%s: ошибка API: %s", command_name, original, exc_info=tb)
            title = "Сервис недоступен"
            message = (
                original.user_message
                if original.user_message
                else MSG_API_UNAVAILABLE.format(service=original.service)
            )
        else:
            logger.error(
                "Команда /%s: необработанная ошибка: %s",
                command_name,
                original,
                exc_info=tb,
            )
            message = MSG_GENERIC_ERROR

        await self._respond_interaction_error(interaction, error_embed(message, title=title))

    @staticmethod
    async def _respond_interaction_error(interaction: discord.Interaction, embed: discord.Embed) -> None:
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            logger.warning("Не удалось отправить Embed с ошибкой пользователю", exc_info=True)


def main() -> None:
    """Запуск бота из переменных окружения / `.env`."""
    try:
        settings = Settings.from_env()
        settings.validate()
    except ValueError as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    setup_logging(settings.log_level)
    bot = DotaBot(settings)
    try:
        bot.run(settings.discord_token, log_handler=None)
    except discord.LoginFailure as exc:
        logging.getLogger(__name__).error("Не удалось войти в Discord: проверьте DISCORD_TOKEN")
        raise SystemExit(1) from exc
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
