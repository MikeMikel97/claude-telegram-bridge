#!/usr/bin/env python3
"""
InfraChecker — периодическая проверка инфраструктуры и живости ботов.
Проверяет диск, память, сервисы, polling агентов → алертит в Telegram.
"""

import asyncio
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import yaml
from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(BASE_DIR / "infra_checker.log"),
    ],
)
logger = logging.getLogger("infra_checker")

# --- Конфигурация ---

PROXY_URL = os.getenv("PROXY_URL", "")
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "3600"))
DISK_THRESHOLD_PERCENT = int(os.getenv("DISK_THRESHOLD", "85"))
RAM_THRESHOLD_PERCENT = int(os.getenv("RAM_THRESHOLD", "90"))
SERVICES_TO_CHECK = os.getenv("CHECK_SERVICES", "claude-agents").split(",")
BOT_LOG_STALE_SECONDS = int(os.getenv("BOT_LOG_STALE_SECONDS", "300"))


def load_notify_config() -> tuple[str, str]:
    """Берёт bot_token и chat_id первого агента для отправки алертов."""
    config_path = BASE_DIR / "bot_manager" / "agents.yaml"
    if not config_path.exists():
        return "", ""
    with open(config_path) as f:
        cfg = yaml.safe_load(f)
    agents = cfg.get("agents", [])
    if not agents:
        return "", ""
    token = agents[0].get("bot_token", "")
    users = agents[0].get("allowed_users", [])
    chat_id = str(users[0]) if users else ""
    return token, chat_id


async def send_telegram(text: str, token: str, chat_id: str):
    """Отправить алерт в Telegram."""
    if not token or not chat_id:
        logger.warning("No bot_token/chat_id configured, skipping Telegram alert")
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": text[:4000], "parse_mode": "Markdown"}
    try:
        client_kwargs = {"proxy": PROXY_URL} if PROXY_URL else {}
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.post(url, json=payload, timeout=15)
            if resp.status_code != 200:
                logger.error(f"Telegram API error: {resp.status_code} {resp.text}")
    except Exception as e:
        logger.error(f"Failed to send Telegram message: {e}")


async def check_infra():
    """Периодически проверяет инфраструктуру и алертит при проблемах."""
    bot_token, chat_id = load_notify_config()
    logger.info(
        f"InfraChecker started: interval={CHECK_INTERVAL}s, "
        f"services={SERVICES_TO_CHECK}, notify={'yes' if bot_token else 'no'}"
    )

    await asyncio.sleep(30)

    while True:
        alerts = []

        # 1. Диск
        try:
            usage = shutil.disk_usage("/")
            disk_percent = (usage.used / usage.total) * 100
            if disk_percent >= DISK_THRESHOLD_PERCENT:
                free_gb = usage.free / (1024 ** 3)
                alerts.append(
                    f"Диск: {disk_percent:.1f}% занято "
                    f"(свободно {free_gb:.1f} GB)"
                )
        except Exception as e:
            alerts.append(f"Ошибка проверки диска: {e}")

        # 2. Память
        try:
            result = subprocess.run(
                ["free", "-m"], capture_output=True, text=True, timeout=5
            )
            for line in result.stdout.splitlines():
                if line.startswith("Mem:"):
                    parts = line.split()
                    total = int(parts[1])
                    available = int(parts[6])
                    used_percent = ((total - available) / total) * 100
                    if used_percent >= RAM_THRESHOLD_PERCENT:
                        alerts.append(
                            f"RAM: {used_percent:.1f}% "
                            f"(свободно {available} MB из {total} MB)"
                        )
                    break
        except Exception as e:
            alerts.append(f"Ошибка проверки памяти: {e}")

        # 3. Сервисы (systemd)
        for service in SERVICES_TO_CHECK:
            service = service.strip()
            if not service:
                continue
            try:
                result = subprocess.run(
                    ["systemctl", "is-active", service],
                    capture_output=True, text=True, timeout=5,
                )
                status = result.stdout.strip()
                if status != "active":
                    alerts.append(f"Сервис `{service}`: {status}")
            except Exception as e:
                alerts.append(f"Ошибка проверки {service}: {e}")

        # 4. Проверка живости polling-а
        bot_log = BASE_DIR / "bot_manager" / "bot.log"
        if bot_log.exists():
            try:
                age = time.time() - bot_log.stat().st_mtime
                if age > BOT_LOG_STALE_SECONDS:
                    minutes = int(age // 60)
                    alerts.append(
                        f"Claude-agents: bot.log не обновлялся {minutes} мин. "
                        f"Polling возможно мёртв!"
                    )
                    subprocess.run(
                        ["sudo", "systemctl", "restart", "claude-agents"],
                        capture_output=True, text=True, timeout=15,
                    )
                    alerts.append("Claude-agents: выполнен автоматический перезапуск")
            except Exception as e:
                alerts.append(f"Ошибка проверки bot.log: {e}")

        # Отправляем алерты
        if alerts:
            # Перечитываем конфиг на случай если обновился
            bot_token, chat_id = load_notify_config()
            text = "*[Infra Checker] Алерт*\n\n"
            for a in alerts:
                text += f"• {a}\n"
            await send_telegram(text, bot_token, chat_id)
            logger.warning(f"Infra alerts: {alerts}")
        else:
            logger.info("Infra check: OK")

        await asyncio.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    asyncio.run(check_infra())
