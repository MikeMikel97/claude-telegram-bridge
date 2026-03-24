#!/usr/bin/env python3
"""
Claude Telegram Agents — точка входа.
Загружает конфигурацию, создаёт и запускает ботов для каждого агента.
Включает health-check и автоматический перезапуск упавших ботов.
"""

import asyncio
import logging
import signal
import sys
from pathlib import Path

from config import load_config
from bot import create_bot
from claude_api import ClaudeAPIAgent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(Path(__file__).parent / "bot.log"),
    ],
)
logger = logging.getLogger("main")

HEALTH_CHECK_INTERVAL = 60  # секунд
MAX_START_RETRIES = 5
RETRY_BASE_DELAY = 10  # секунд


async def start_bot_with_retry(app, name: str, max_retries: int = MAX_START_RETRIES):
    """Запускает бота с retry и экспоненциальным backoff."""
    for attempt in range(1, max_retries + 1):
        try:
            await app.initialize()
            await app.start()
            await app.updater.start_polling(drop_pending_updates=True)
            logger.info(f"[{name}] Бот запущен (попытка {attempt})")
            return True
        except Exception as e:
            logger.error(
                f"[{name}] Ошибка запуска (попытка {attempt}/{max_retries}): {e}"
            )
            # Корректно останавливаем, если частично запустился
            try:
                if app.updater.running:
                    await app.updater.stop()
                if app.running:
                    await app.stop()
                await app.shutdown()
            except Exception:
                pass
            if attempt < max_retries:
                delay = RETRY_BASE_DELAY * (2 ** (attempt - 1))
                logger.info(f"[{name}] Повторная попытка через {delay} сек...")
                await asyncio.sleep(delay)
            else:
                logger.error(f"[{name}] Не удалось запустить после {max_retries} попыток")
                return False


async def restart_bot(bot_entry: dict):
    """Перезапускает упавшего бота."""
    name = bot_entry["name"]
    logger.warning(f"[{name}] Перезапуск бота...")

    old_app = bot_entry["app"]
    try:
        if old_app.updater.running:
            await old_app.updater.stop()
        if old_app.running:
            await old_app.stop()
        await old_app.shutdown()
    except Exception as e:
        logger.warning(f"[{name}] Ошибка при остановке старого бота: {e}")

    # Пересоздаём бота
    new_app = create_bot(
        agent=bot_entry["agent"],
        bot_token=bot_entry["bot_token"],
        allowed_users=bot_entry["allowed_users"],
        max_file_size_mb=bot_entry["max_file_size_mb"],
    )

    success = await start_bot_with_retry(new_app, name)
    if success:
        bot_entry["app"] = new_app
        logger.info(f"[{name}] Бот перезапущен успешно")
    else:
        bot_entry["app"] = new_app
        logger.error(f"[{name}] Не удалось перезапустить бота")

    return success


async def health_check(bots: list[dict], stop_event: asyncio.Event):
    """Периодически проверяет, что polling жив, и перезапускает упавших."""
    await asyncio.sleep(30)  # даём ботам стартовать

    while not stop_event.is_set():
        for bot_entry in bots:
            name = bot_entry["name"]
            app = bot_entry["app"]

            try:
                updater_running = app.updater.running
            except Exception:
                updater_running = False

            if not updater_running:
                logger.error(f"[{name}] Polling мёртв! Запускаю перезапуск...")
                await restart_bot(bot_entry)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=HEALTH_CHECK_INTERVAL)
            break  # stop_event сработал
        except asyncio.TimeoutError:
            pass  # нормально, продолжаем цикл


async def main():
    config = load_config()
    global_cfg = config["global"]
    bots = []

    for agent_cfg in config["agents"]:
        name = agent_cfg["name"]
        directory = agent_cfg["directory"]

        if not Path(directory).is_dir():
            logger.error(f"[{name}] Директория не найдена: {directory}")
            continue

        for subdir in ["inbox", "output", "scripts"]:
            (Path(directory) / subdir).mkdir(exist_ok=True)

        claude_md_dir = agent_cfg.get("claude_md_dir", directory)
        claude_md = Path(claude_md_dir) / "CLAUDE.md"
        if not claude_md.exists():
            logger.warning(f"[{name}] CLAUDE.md не найден в {claude_md_dir}.")

        agent = ClaudeAPIAgent(
            name=name,
            work_dir=directory,
            model=agent_cfg.get("model", global_cfg["anthropic_model"]),
            max_tokens=agent_cfg.get("max_tokens", global_cfg["max_tokens"]),
            max_turns=agent_cfg.get("max_turns", global_cfg["max_turns"]),
            max_history=agent_cfg.get(
                "max_history_messages", global_cfg["max_history_messages"]
            ),
            command_timeout=agent_cfg.get(
                "command_timeout", global_cfg["command_timeout"]
            ),
            tools_type=agent_cfg.get("tools", "generic"),
            claude_md_dir=claude_md_dir,
        )

        max_file_size_mb = agent_cfg.get(
            "max_file_size_mb", global_cfg["max_file_size_mb"]
        )

        app = create_bot(
            agent=agent,
            bot_token=agent_cfg["bot_token"],
            allowed_users=agent_cfg["allowed_users"],
            max_file_size_mb=max_file_size_mb,
        )

        success = await start_bot_with_retry(app, name)

        bot_entry = {
            "name": name,
            "app": app,
            "agent": agent,
            "bot_token": agent_cfg["bot_token"],
            "allowed_users": agent_cfg["allowed_users"],
            "max_file_size_mb": max_file_size_mb,
        }
        bots.append(bot_entry)

        if not success:
            logger.warning(f"[{name}] Бот не стартовал, будет перезапущен health-check-ом")

    running_count = sum(1 for b in bots if b["app"].updater.running)
    logger.info(f"Запущено агентов: {running_count}/{len(bots)}")

    if not bots:
        logger.error("Ни один агент не создан. Проверьте agents.yaml.")
        sys.exit(1)

    stop_event = asyncio.Event()

    def handle_signal():
        logger.info("Получен сигнал завершения...")
        stop_event.set()

    loop = asyncio.get_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, handle_signal)

    # Запускаем health-check в фоне
    health_task = asyncio.create_task(health_check(bots, stop_event))

    await stop_event.wait()

    logger.info("Остановка ботов...")
    health_task.cancel()
    try:
        await health_task
    except asyncio.CancelledError:
        pass

    for bot_entry in bots:
        app = bot_entry["app"]
        try:
            if app.updater.running:
                await app.updater.stop()
            if app.running:
                await app.stop()
            await app.shutdown()
        except Exception as e:
            logger.warning(f"[{bot_entry[name]}] Ошибка при остановке: {e}")

    logger.info("Все боты остановлены.")


if __name__ == "__main__":
    asyncio.run(main())
