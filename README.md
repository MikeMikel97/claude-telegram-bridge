# Claude Telegram Bridge

Универсальный бридж между Claude API и Telegram. Позволяет создавать AI-агентов, каждый из которых — отдельный Telegram-бот с доступом к файлам, командам и инструментам в своей рабочей директории.

## Возможности

- **Мульти-агент** — запускайте несколько ботов с разными ролями из одного процесса
- **Tool-use loop** — агенты могут читать/писать файлы, выполнять команды, устанавливать пакеты
- **CLAUDE.md** — каждый агент настраивается через собственный CLAUDE.md (системный промпт)
- **Прокси** — поддержка HTTP-прокси для Telegram API (актуально для RU-серверов)
- **Health-check** — автоматический перезапуск упавших ботов
- **CLI** — управление агентами из терминала (`claude-agent add/remove/list/restart`)
- **Sandbox** — выполнение команд ограничено рабочей директорией агента

## Быстрый старт

### 1. Требования

- Python 3.11+
- Сервер с доступом к интернету
- Telegram Bot Token (получить у [@BotFather](https://t.me/BotFather))
- Anthropic API Key

### 2. Установка

```bash
# Клонируем
git clone https://github.com/MikeMikel97/claude-telegram-bridge.git
cd claude-telegram-bridge

# Создаём venv
python3 -m venv venv
source venv/bin/activate
pip install anthropic python-telegram-bot pyyaml python-dotenv httpx

# Настраиваем
cp .env.example .env
nano .env  # вставляем ANTHROPIC_API_KEY

cp bot_manager/agents.yaml.example bot_manager/agents.yaml
nano bot_manager/agents.yaml  # добавляем ботов
```

### 3. Создание Telegram-бота

1. Откройте [@BotFather](https://t.me/BotFather) в Telegram
2. `/newbot` → придумайте имя → получите токен
3. Узнайте свой Telegram user ID через [@userinfobot](https://t.me/userinfobot)
4. Добавьте токен и user ID в `agents.yaml`

### 4. Настройка агента

Каждый агент — это запись в `agents.yaml`:

```yaml
agents:
  - name: "MyAgent"
    directory: "/path/to/workdir"      # рабочая директория агента
    bot_token: "123456:ABC..."         # токен от BotFather
    allowed_users:
      - 123456789                      # ваш Telegram user ID
```

Создайте `CLAUDE.md` в рабочей директории агента для настройки его роли:

```markdown
## Роль
Ты — DevOps-инженер. Следишь за логами, проверяешь сервисы.

## Инструкции
- Проверяй статус сервисов через systemctl
- При обнаружении проблем — предлагай решение
```

### 5. Запуск

```bash
# Напрямую
cd bot_manager
python3 main.py

# Через CLI
sudo ln -sf $(pwd)/claude-agent /usr/local/bin/claude-agent
claude-agent start
```

### 6. Systemd (для продакшена)

```bash
# Копируем сервис
sudo cp systemd/claude-agents.service /etc/systemd/system/
sudo nano /etc/systemd/system/claude-agents.service  # поправьте пути

sudo systemctl daemon-reload
sudo systemctl enable claude-agents
sudo systemctl start claude-agents
```

## CLI — управление агентами

```bash
claude-agent list                    # список агентов
claude-agent add --name Bot --dir /home/user/project --token "TOKEN" --users 123
claude-agent remove Bot              # удалить агента
claude-agent status                  # статус сервиса
claude-agent logs 100                # последние 100 строк лога
claude-agent restart                 # перезапустить
```

## Конфигурация

### agents.yaml

```yaml
global:
  anthropic_model: "claude-sonnet-4-6"   # модель по умолчанию
  max_tokens: 16384                       # макс токенов ответа
  max_turns: 30                           # макс итераций tool-use
  max_history_messages: 50                # размер контекста диалога
  max_file_size_mb: 50                    # макс размер файла для Telegram
  command_timeout: 300                    # таймаут команд (сек)

agents:
  - name: "AgentName"
    directory: "/path/to/workdir"
    claude_md_dir: "/optional/path"       # если CLAUDE.md в другом месте
    bot_token: "BOT_TOKEN"
    allowed_users: [USER_ID]
    model: "claude-opus-4-6"              # переопределить модель
    max_turns: 50                         # переопределить лимиты
```

### .env

```
ANTHROPIC_API_KEY=sk-ant-...
```

### Прокси

Если Telegram API заблокирован, укажите HTTP-прокси в `bot_manager/claude_api.py`:

```python
PROXY_URL = "http://127.0.0.1:10809"  # или "" если прокси не нужен
```

## Архитектура

```
claude-telegram-bridge/
├── .env                       # API ключи
├── claude-agent               # CLI для управления
├── infra_checker.py           # мониторинг + health-check (опционально)
├── bot_manager/
│   ├── agents.yaml            # конфигурация агентов
│   ├── main.py                # точка входа, запуск ботов, health-check
│   ├── bot.py                 # Telegram-хендлеры
│   ├── claude_api.py          # клиент Anthropic API с tool-use
│   ├── executor.py            # безопасное выполнение инструментов
│   ├── tools.py               # определения инструментов для Claude
│   ├── config.py              # загрузка конфигурации
│   └── utils.py               # утилиты
└── systemd/
    ├── claude-agents.service  # systemd unit для ботов
    └── infra-checker.service  # systemd unit для мониторинга
```

## Telegram-команды бота

| Команда | Описание |
|---------|----------|
| `/start` | Информация об агенте |
| `/reset` | Сбросить контекст диалога |
| `/files` | Показать файлы рабочей директории |
| `/output` | Отправить файлы из output/ |
| `/status` | Статус агента (модель, история, лимиты) |

Текстовые сообщения → обрабатываются Claude. Файлы/фото → сохраняются в `inbox/`.

## Инструменты агента

Каждый агент имеет доступ к:

- `read_file` — чтение файлов
- `write_file` — создание/запись файлов
- `list_directory` — просмотр директории
- `execute_command` — выполнение shell-команд
- `install_package` — установка пакетов (pip/apt/npm)
- `search_files` — поиск по содержимому файлов (grep)

Все операции sandboxed — ограничены рабочей директорией агента.
