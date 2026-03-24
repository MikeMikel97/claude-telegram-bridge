"""
Безопасное выполнение инструментов агента.
Все операции ограничены рабочей директорией (sandbox).
Синхронные методы — вызываются через asyncio.to_thread() из claude_api.py.
"""

import subprocess
import logging
import os
from pathlib import Path

logger = logging.getLogger("executor")


class ToolExecutor:
    """Выполняет инструменты агента в безопасном окружении."""

    # Команды, которые НИКОГДА нельзя выполнять
    BLOCKED_PATTERNS = [
        "rm -rf /",
        "rm -rf /*",
        "mkfs",
        "dd if=/dev",
        "> /dev/sd",
        ":(){ :|:& };:",  # fork bomb
        "chmod -R 777 /",
        "shutdown",
        "reboot",
        "init 0",
        "init 6",
        "halt",
        "poweroff",
    ]

    def __init__(self, work_dir: str, command_timeout: int = 300):
        self.work_dir = Path(work_dir).resolve()
        self.command_timeout = command_timeout

    def _validate_path(self, rel_path: str) -> Path:
        """
        Проверяет, что путь не выходит за рабочую директорию.
        Возвращает абсолютный путь.
        """
        full = (self.work_dir / rel_path).resolve()

        if not str(full).startswith(str(self.work_dir)):
            raise PermissionError(
                f"Доступ запрещён: путь выходит за пределы "
                f"рабочей директории ({rel_path})"
            )

        return full

    def _check_command_safety(self, command: str):
        """Блокирует опасные команды."""
        cmd_lower = command.lower().strip()

        for pattern in self.BLOCKED_PATTERNS:
            if pattern in cmd_lower:
                raise PermissionError(
                    f"Команда заблокирована: содержит '{pattern}'"
                )

    def execute(self, tool_name: str, tool_input: dict) -> str:
        """
        Выполняет инструмент и возвращает текстовый результат.
        Все ошибки ловятся и возвращаются как текст.
        """
        try:
            method = getattr(self, f"_tool_{tool_name}", None)
            if not method:
                return f"Неизвестный инструмент: {tool_name}"
            return method(tool_input)
        except PermissionError as e:
            return str(e)
        except Exception as e:
            logger.exception(f"Tool {tool_name} error")
            return f"Ошибка: {type(e).__name__}: {e}"

    # --- Реализация инструментов ---

    def _tool_read_file(self, inp: dict) -> str:
        path = self._validate_path(inp["path"])

        if not path.exists():
            return f"Файл не найден: {inp['path']}"
        if not path.is_file():
            return f"Это не файл: {inp['path']}"

        size = path.stat().st_size
        if size > 10 * 1024 * 1024:  # 10 MB
            return (
                f"Файл слишком большой ({size / 1024 / 1024:.1f} MB). "
                f"Используй execute_command с head/tail/awk для чтения части."
            )

        encoding = inp.get("encoding", "utf-8")
        max_lines = inp.get("max_lines", 0)

        try:
            text = path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            return (
                f"Не удалось прочитать как текст ({encoding}). "
                f"Попробуй другую кодировку или бинарное чтение через команду."
            )

        if max_lines > 0:
            lines = text.splitlines()
            text = "\n".join(lines[:max_lines])
            if len(lines) > max_lines:
                text += f"\n\n... (показано {max_lines} из {len(lines)} строк)"

        return text

    def _tool_write_file(self, inp: dict) -> str:
        path = self._validate_path(inp["path"])
        path.parent.mkdir(parents=True, exist_ok=True)

        mode = inp.get("mode", "write")
        content = inp["content"]

        if mode == "append":
            with open(path, "a", encoding="utf-8") as f:
                f.write(content)
        else:
            path.write_text(content, encoding="utf-8")

        size = path.stat().st_size
        return f"Файл записан: {inp['path']} ({size:,} байт, режим: {mode})"

    def _tool_list_directory(self, inp: dict) -> str:
        rel = inp.get("path", ".")
        path = self._validate_path(rel)

        if not path.exists():
            return f"Директория не найдена: {rel}"
        if not path.is_dir():
            return f"Это не директория: {rel}"

        recursive = inp.get("recursive", False)
        max_items = inp.get("max_items", 300)

        items = []
        iterator = path.rglob("*") if recursive else path.iterdir()

        for i, p in enumerate(sorted(iterator)):
            if i >= max_items:
                items.append(f"\n... и ещё файлы (показано {max_items})")
                break

            rel_p = p.relative_to(self.work_dir)
            if p.is_dir():
                items.append(f"[DIR] {rel_p}/")
            else:
                size = p.stat().st_size
                if size < 1024:
                    size_str = f"{size} B"
                elif size < 1024 * 1024:
                    size_str = f"{size / 1024:.1f} KB"
                else:
                    size_str = f"{size / 1024 / 1024:.1f} MB"
                items.append(f"[FILE] {rel_p} ({size_str})")

        if not items:
            return f"Директория пуста: {rel}"

        return "\n".join(items)

    def _tool_execute_command(self, inp: dict) -> str:
        command = inp["command"]
        self._check_command_safety(command)

        timeout = min(
            inp.get("timeout", self.command_timeout),
            self.command_timeout,
        )

        try:
            result = subprocess.run(
                command,
                shell=True,
                cwd=str(self.work_dir),
                capture_output=True,
                text=True,
                timeout=timeout,
                env=self._build_env(),
            )

            output = ""
            if result.stdout:
                output += result.stdout
            if result.stderr:
                if output:
                    output += "\n"
                output += f"[STDERR]:\n{result.stderr}"
            if not output:
                output = "(пустой вывод)"

            output += f"\n[Exit code: {result.returncode}]"

            if len(output) > 100_000:
                output = (
                    output[:50_000]
                    + "\n\n... (вывод обрезан) ...\n\n"
                    + output[-50_000:]
                )

            return output

        except subprocess.TimeoutExpired:
            return (
                f"Таймаут: команда не завершилась за {timeout} сек.\n"
                f"Попробуй разбить на части или использовать & для фона."
            )

    def _tool_install_package(self, inp: dict) -> str:
        package = inp["package"]
        manager = inp.get("manager", "pip")

        if any(c in package for c in [";", "&", "|", "`", "$", "(", ")"]):
            return "Недопустимые символы в имени пакета"

        if manager == "pip":
            cmd = f"pip install {package}"
        elif manager == "apt":
            cmd = f"sudo apt-get install -y {package}"
        elif manager == "npm":
            cmd = f"npm install {package}"
        else:
            return f"Неизвестный менеджер: {manager}"

        return self._tool_execute_command({"command": cmd, "timeout": 120})

    def _tool_search_files(self, inp: dict) -> str:
        pattern = inp["pattern"]
        path = inp.get("path", ".")
        file_pattern = inp.get("file_pattern", "")

        cmd_parts = ["grep", "-rn", "--color=never"]

        if file_pattern:
            cmd_parts.extend(["--include", file_pattern])

        cmd_parts.extend([pattern, path])
        cmd = " ".join(f'"{p}"' if " " in p else p for p in cmd_parts)

        return self._tool_execute_command({"command": cmd, "timeout": 30})

    def _build_env(self) -> dict:
        """Собирает переменные окружения для команд."""
        env = os.environ.copy()
        env["HOME"] = str(self.work_dir)
        env["LANG"] = "en_US.UTF-8"
        return env
