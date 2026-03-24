"""Загрузка и валидация конфигурации из agents.yaml."""

import os
import yaml
import logging
from pathlib import Path
from dotenv import load_dotenv

logger = logging.getLogger("config")

# Корень проекта (на уровень выше bot_manager/)
BASE_DIR = Path(__file__).parent.parent

# Загружаем .env из корня проекта
load_dotenv(BASE_DIR / ".env")

CONFIG_PATH = Path(__file__).parent / "agents.yaml"

DEFAULTS = {
    "anthropic_model": "claude-sonnet-4-6",
    "max_tokens": 16384,
    "max_turns": 30,
    "max_history_messages": 50,
    "max_file_size_mb": 50,
    "command_timeout": 300,
}


def load_config() -> dict:
    """Загружает agents.yaml и валидирует."""

    if not CONFIG_PATH.exists():
        raise FileNotFoundError(f"Конфигурация не найдена: {CONFIG_PATH}")

    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    # Применяем дефолты к global
    global_cfg = config.get("global", {})
    for key, default in DEFAULTS.items():
        global_cfg.setdefault(key, default)
    config["global"] = global_cfg

    # Валидация агентов
    agents = config.get("agents", [])
    if not agents:
        raise ValueError("Нет агентов в agents.yaml")

    for i, agent in enumerate(agents):
        required = ["name", "directory", "bot_token", "allowed_users"]
        for field in required:
            if field not in agent:
                raise ValueError(
                    f"Агент #{i}: отсутствует обязательное поле '{field}'"
                )

    # Проверяем API ключ
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise ValueError(
            "ANTHROPIC_API_KEY не установлен. "
            f"Добавьте его в {BASE_DIR / '.env'}"
        )

    logger.info(
        f"Загружено {len(agents)} агентов, "
        f"модель: {global_cfg['anthropic_model']}"
    )
    return config
