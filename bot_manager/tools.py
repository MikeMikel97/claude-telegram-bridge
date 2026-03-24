"""
Определение инструментов (tools) для Anthropic API.
Каждый tool = JSON-схема, которую Claude использует для вызова.
"""


def build_tools() -> list[dict]:
    """Возвращает список всех доступных инструментов."""

    return [
        # === Файловая система ===
        {
            "name": "read_file",
            "description": (
                "Прочитать содержимое файла. Путь относительно "
                "рабочей директории. Поддерживает текстовые файлы, "
                "CSV, JSON, YAML, код и т.д."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Относительный путь к файлу (например: data/sales.csv)",
                    },
                    "encoding": {
                        "type": "string",
                        "description": "Кодировка файла",
                        "default": "utf-8",
                    },
                    "max_lines": {
                        "type": "integer",
                        "description": "Максимум строк для чтения. 0 = весь файл (по умолчанию)",
                        "default": 0,
                    },
                },
                "required": ["path"],
            },
        },
        {
            "name": "write_file",
            "description": (
                "Записать содержимое в файл. "
                "Создаёт директории автоматически. "
                "Для результатов используй папку output/."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Относительный путь к файлу",
                    },
                    "content": {
                        "type": "string",
                        "description": "Содержимое для записи",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["write", "append"],
                        "description": "write — перезаписать, append — дописать в конец",
                        "default": "write",
                    },
                },
                "required": ["path", "content"],
            },
        },
        {
            "name": "list_directory",
            "description": "Показать содержимое директории: файлы, размеры, вложенные папки.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Относительный путь к директории (по умолчанию: корень)",
                        "default": ".",
                    },
                    "recursive": {
                        "type": "boolean",
                        "description": "Показать вложенные папки рекурсивно",
                        "default": False,
                    },
                    "max_items": {
                        "type": "integer",
                        "description": "Макс количество элементов",
                        "default": 300,
                    },
                },
            },
        },
        # === Выполнение команд ===
        {
            "name": "execute_command",
            "description": (
                "Выполнить shell-команду в рабочей директории. "
                "Можно запускать Python-скрипты, обрабатывать данные, "
                "использовать curl, jq, awk и любые CLI-утилиты. "
                "Для длительных задач используй & или nohup."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Shell-команда для выполнения",
                    },
                    "timeout": {
                        "type": "integer",
                        "description": "Таймаут в секундах (по умолчанию: из конфига агента)",
                    },
                },
                "required": ["command"],
            },
        },
        # === Установка пакетов ===
        {
            "name": "install_package",
            "description": (
                "Установить пакет. pip — Python пакеты, "
                "apt — системные, npm — Node.js. "
                "Перед установкой проверь командой, не установлен ли пакет уже."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "package": {
                        "type": "string",
                        "description": "Имя пакета (например: pandas, nodejs, sharp)",
                    },
                    "manager": {
                        "type": "string",
                        "enum": ["pip", "apt", "npm"],
                        "description": "Менеджер пакетов",
                        "default": "pip",
                    },
                },
                "required": ["package"],
            },
        },
        # === Поиск по файлам ===
        {
            "name": "search_files",
            "description": (
                "Поиск текста в файлах (grep). "
                "Полезно для поиска данных, паттернов, ошибок."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Regex-паттерн для поиска (или простой текст)",
                    },
                    "path": {
                        "type": "string",
                        "description": "Директория или файл для поиска",
                        "default": ".",
                    },
                    "file_pattern": {
                        "type": "string",
                        "description": "Фильтр по имени файла (например: *.csv, *.py)",
                    },
                },
                "required": ["pattern"],
            },
        },
    ]
