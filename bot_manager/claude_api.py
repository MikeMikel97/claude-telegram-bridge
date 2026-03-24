"""
Async-клиент Anthropic API с agentic tool-use loop.
Каждый агент = экземпляр ClaudeAPIAgent со своей директорией и CLAUDE.md.
"""

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Optional, Callable, Awaitable

import httpx
import anthropic

from tools import build_tools
from executor import ToolExecutor

# Прокси для обхода блокировок (Xray на сервере)
PROXY_URL = "http://127.0.0.1:10809"

logger = logging.getLogger("claude_api")


BASE_SYSTEM_PROMPT = """Ты — AI-агент, работающий на сервере через Telegram.
Пользователь общается с тобой через Telegram-бота.

## Твои возможности
У тебя есть инструменты для работы с файлами и выполнения команд.
Ты можешь устанавливать пакеты, писать и запускать скрипты,
анализировать данные — всё в рамках своей рабочей директории.

## Общие правила
- Результаты сохраняй в папку `output/` — оттуда они автоматически отправятся пользователю в Telegram.
- Файлы от пользователя появляются в `inbox/`.
- Отвечай кратко и по делу — это Telegram, не эссе.
- Если создаёшь файл для пользователя, сообщи его имя.
- Если задача сложная — сначала составь план, потом выполняй.
- Если что-то не получается — скажи честно, предложи альтернативу.

## Форматирование для Telegram
- Используй Markdown-разметку: *bold*, _italic_, `code`, ```блоки кода```
- Не делай слишком длинные сообщения (до 3000 символов)
- Для длинных результатов — сохрани в файл и скажи об этом
"""


class ClaudeAPIAgent:
    """Один AI-агент с привязкой к директории и CLAUDE.md."""

    def __init__(
        self,
        name: str,
        work_dir: str,
        model: str,
        max_tokens: int,
        max_turns: int,
        max_history: int,
        command_timeout: int,
        tools_type: str = "generic",
        claude_md_dir: str = "",
    ):
        self.name = name
        self.work_dir = Path(work_dir).resolve()
        self.claude_md_dir = Path(claude_md_dir).resolve() if claude_md_dir else self.work_dir
        self.model = model
        self.max_tokens = max_tokens
        self.max_turns = max_turns
        self.max_history = max_history
        self.command_timeout = command_timeout
        self.tools_type = tools_type

        self.client = anthropic.AsyncAnthropic(
            http_client=httpx.AsyncClient(proxy=PROXY_URL),
        )
        self.tools = build_tools()

        self.executor = ToolExecutor(
            work_dir=str(self.work_dir),
            command_timeout=command_timeout,
        )

        # История диалогов: user_id -> list of messages
        self.histories: dict[int, list] = {}

        self._claude_md_cache: Optional[str] = None
        self._claude_md_mtime: float = 0

        logger.info(f"[{name}] Инициализирован: {work_dir}")

    def _load_claude_md(self) -> str:
        claude_md_path = self.claude_md_dir / "CLAUDE.md"

        if not claude_md_path.exists():
            return ""

        current_mtime = claude_md_path.stat().st_mtime
        if current_mtime != self._claude_md_mtime:
            self._claude_md_cache = claude_md_path.read_text(encoding="utf-8")
            self._claude_md_mtime = current_mtime
            logger.info(f"[{self.name}] CLAUDE.md перезагружен")

        return self._claude_md_cache or ""

    def _build_system_prompt(self) -> str:
        claude_md = self._load_claude_md()
        parts = [BASE_SYSTEM_PROMPT]

        if claude_md:
            parts.append(
                f"\n---\n\n"
                f"## Инструкции этого агента (из CLAUDE.md)\n\n"
                f"{claude_md}"
            )

        parts.append(
            f"\n---\n\n"
            f"## Контекст окружения\n"
            f"- Рабочая директория: `{self.work_dir}`\n"
            f"- Имя агента: {self.name}\n"
            f"- Текущее время: {{current_time}}\n"
        )

        return "\n".join(parts)

    def get_history(self, user_id: int) -> list:
        if user_id not in self.histories:
            self.histories[user_id] = []
        return self.histories[user_id]

    def reset_history(self, user_id: int):
        self.histories.pop(user_id, None)
        logger.info(f"[{self.name}] История сброшена для user={user_id}")

    def _trim_history(self, history: list):
        if len(history) > self.max_history:
            trimmed = history[-self.max_history:]
            if trimmed and trimmed[0].get("role") != "user":
                trimmed = trimmed[1:]
            history.clear()
            history.extend(trimmed)

    async def chat(
        self,
        user_id: int,
        message: str,
        on_status: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> dict:
        """
        Отправить сообщение агенту и получить ответ.
        Returns: {"text": "...", "output_files": [...]}
        """
        history = self.get_history(user_id)
        history.append({"role": "user", "content": message})
        self._trim_history(history)

        system_prompt = self._build_system_prompt().replace(
            "{current_time}",
            time.strftime("%Y-%m-%d %H:%M:%S"),
        )

        output_dir = self.work_dir / "output"
        files_before = set(output_dir.rglob("*")) if output_dir.exists() else set()

        for iteration in range(self.max_turns):
            try:
                response = await self.client.messages.create(
                    model=self.model,
                    max_tokens=self.max_tokens,
                    system=system_prompt,
                    tools=self.tools,
                    messages=history,
                )
            except anthropic.APIError as e:
                logger.error(f"[{self.name}] API error: {e}")
                return {
                    "text": f"Ошибка API: {e.message}",
                    "output_files": [],
                }

            history.append({
                "role": "assistant",
                "content": response.content,
            })

            if response.stop_reason == "end_turn":
                text_parts = [
                    block.text
                    for block in response.content
                    if block.type == "text"
                ]
                final_text = "\n".join(text_parts) if text_parts else ""

                files_after = (
                    set(output_dir.rglob("*")) if output_dir.exists() else set()
                )
                new_files = [
                    str(f.relative_to(self.work_dir))
                    for f in (files_after - files_before)
                    if f.is_file()
                ]

                return {"text": final_text, "output_files": new_files}

            if response.stop_reason == "tool_use":
                tool_results = []

                for block in response.content:
                    if block.type != "tool_use":
                        continue

                    tool_name = block.name
                    tool_input = block.input

                    if on_status:
                        try:
                            await on_status(f"Выполняю: {tool_name}...")
                        except Exception:
                            pass

                    logger.info(
                        f"[{self.name}] Tool: {tool_name} "
                        f"({json.dumps(tool_input, ensure_ascii=False)[:200]})"
                    )

                    result = await asyncio.to_thread(
                        self.executor.execute, tool_name, tool_input
                    )

                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result[:100_000],
                    })

                history.append({
                    "role": "user",
                    "content": tool_results,
                })
                continue

            logger.warning(f"[{self.name}] Unexpected stop_reason: {response.stop_reason}")
            break

        return {
            "text": "Агент достиг лимита итераций. Попробуйте упростить задачу.",
            "output_files": [],
        }
