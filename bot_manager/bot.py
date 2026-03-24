"""
Telegram-бот для одного агента.
Обрабатывает сообщения, файлы, фото и команды.
"""

import asyncio
import logging
from pathlib import Path

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    MessageHandler,
    CommandHandler,
    filters,
    ContextTypes,
)
from telegram.constants import ChatAction, ParseMode

from claude_api import ClaudeAPIAgent, PROXY_URL
from utils import split_message, format_file_size

logger = logging.getLogger("bot")


def create_bot(
    agent: ClaudeAPIAgent,
    bot_token: str,
    allowed_users: list[int],
    max_file_size_mb: int = 50,
):
    """Создаёт и настраивает Telegram Application для агента."""

    async def check_access(update: Update) -> bool:
        user_id = update.effective_user.id
        if user_id not in allowed_users:
            logger.warning(
                f"[{agent.name}] Доступ запрещён: "
                f"user={user_id} (@{update.effective_user.username})"
            )
            await update.message.reply_text("У вас нет доступа к этому агенту.")
            return False
        return True

    async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not await check_access(update):
            return

        claude_md_path = agent.work_dir / "CLAUDE.md"
        role = ""
        if claude_md_path.exists():
            text = claude_md_path.read_text(encoding="utf-8")
            for line in text.split("\n"):
                if line.startswith("## Роль"):
                    idx = text.index(line) + len(line)
                    rest = text[idx:].strip()
                    end = rest.find("\n##")
                    role = rest[:end].strip() if end > 0 else rest[:200]
                    break

        msg = (
            f"*Агент: {agent.name}*\n\n"
            f"`{agent.work_dir}`\n"
        )
        if role:
            msg += f"\n{role}\n"
        msg += (
            "\n*Команды:*\n"
            "/reset — сбросить контекст диалога\n"
            "/files — показать файлы агента\n"
            "/output — показать файлы в output/\n"
            "/status — информация об агенте\n"
            "\nОтправьте текст или файл — я приступлю к работе."
        )

        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)

    async def cmd_reset(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not await check_access(update):
            return
        agent.reset_history(update.effective_user.id)
        await update.message.reply_text("Контекст диалога сброшен.")

    async def cmd_files(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not await check_access(update):
            return
        result = agent.executor.execute(
            "list_directory",
            {"path": ".", "recursive": True, "max_items": 100},
        )
        for chunk in split_message(f"*Файлы агента:*\n\n{result}", 4000):
            await update.message.reply_text(chunk)

    async def cmd_output(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not await check_access(update):
            return
        output_dir = agent.work_dir / "output"
        if not output_dir.exists() or not any(output_dir.iterdir()):
            await update.message.reply_text("Папка output/ пуста.")
            return
        for file_path in sorted(output_dir.rglob("*")):
            if not file_path.is_file():
                continue
            await send_file(update, file_path, max_file_size_mb)

    async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not await check_access(update):
            return
        user_id = update.effective_user.id
        history = agent.get_history(user_id)
        claude_md = agent.work_dir / "CLAUDE.md"
        has_md = "есть" if claude_md.exists() else "не найден"
        msg = (
            f"*Статус агента {agent.name}*\n\n"
            f"Директория: `{agent.work_dir}`\n"
            f"Модель: `{agent.model}`\n"
            f"Сообщений в истории: {len(history)}\n"
            f"CLAUDE.md: {has_md}\n"
            f"Макс итераций: {agent.max_turns}\n"
            f"Таймаут команд: {agent.command_timeout} сек\n"
        )
        await update.message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)

    async def handle_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not await check_access(update):
            return

        user_id = update.effective_user.id
        chat_id = update.effective_chat.id
        prompt = update.message.text

        status_msg = await update.message.reply_text("Думаю...")
        typing_task = asyncio.create_task(keep_typing(ctx.bot, chat_id))

        async def on_status(text: str):
            try:
                await status_msg.edit_text(text)
            except Exception:
                pass

        try:
            result = await agent.chat(user_id, prompt, on_status=on_status)
        except Exception as e:
            logger.exception(f"[{agent.name}] Chat error")
            result = {"text": f"Ошибка: {e}", "output_files": []}
        finally:
            typing_task.cancel()
            try:
                await typing_task
            except asyncio.CancelledError:
                pass

        try:
            await status_msg.delete()
        except Exception:
            pass

        if result["text"]:
            for chunk in split_message(result["text"], 4000):
                try:
                    await update.message.reply_text(
                        chunk, parse_mode=ParseMode.MARKDOWN
                    )
                except Exception:
                    await update.message.reply_text(chunk)

        for rel_path in result.get("output_files", []):
            file_path = agent.work_dir / rel_path
            if file_path.exists() and file_path.is_file():
                await send_file(update, file_path, max_file_size_mb)

    async def handle_document(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not await check_access(update):
            return
        doc = update.message.document
        if not doc:
            return
        inbox = agent.work_dir / "inbox"
        inbox.mkdir(exist_ok=True)
        dest = inbox / doc.file_name
        file = await ctx.bot.get_file(doc.file_id)
        await file.download_to_drive(str(dest))
        size_str = format_file_size(dest.stat().st_size)
        await update.message.reply_text(
            f"Файл сохранён: `inbox/{doc.file_name}` ({size_str})",
            parse_mode=ParseMode.MARKDOWN,
        )
        caption = update.message.caption
        if caption:
            prompt = (
                f"Пользователь загрузил файл `inbox/{doc.file_name}` "
                f"({size_str}). Задача: {caption}"
            )
            update.message.text = prompt
            await handle_message(update, ctx)
        else:
            await update.message.reply_text(
                "Файл загружен. Что с ним сделать? Напишите задачу текстом."
            )

    async def handle_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if not await check_access(update):
            return
        photo = update.message.photo[-1]
        inbox = agent.work_dir / "inbox"
        inbox.mkdir(exist_ok=True)
        dest = inbox / f"photo_{photo.file_unique_id}.jpg"
        file = await ctx.bot.get_file(photo.file_id)
        await file.download_to_drive(str(dest))
        size_str = format_file_size(dest.stat().st_size)
        await update.message.reply_text(
            f"Фото сохранено: `inbox/{dest.name}` ({size_str})",
            parse_mode=ParseMode.MARKDOWN,
        )
        caption = update.message.caption
        if caption:
            update.message.text = (
                f"Пользователь загрузил фото `inbox/{dest.name}` "
                f"({size_str}). Задача: {caption}"
            )
            await handle_message(update, ctx)
        else:
            await update.message.reply_text(
                "Фото сохранено. Что с ним сделать? Напишите задачу текстом."
            )

    async def send_file(update: Update, file_path: Path, max_mb: int):
        size = file_path.stat().st_size
        if size > max_mb * 1024 * 1024:
            await update.message.reply_text(
                f"Файл `{file_path.name}` слишком большой "
                f"({format_file_size(size)}) для отправки в Telegram.",
                parse_mode=ParseMode.MARKDOWN,
            )
            return
        try:
            with open(file_path, "rb") as f:
                await update.message.reply_document(
                    document=f,
                    filename=file_path.name,
                    caption=f"{file_path.name}",
                )
        except Exception as e:
            logger.error(f"Failed to send file {file_path}: {e}")
            await update.message.reply_text(
                f"Не удалось отправить файл: {file_path.name}"
            )

    async def keep_typing(bot, chat_id: int):
        try:
            while True:
                await bot.send_chat_action(
                    chat_id=chat_id, action=ChatAction.TYPING
                )
                await asyncio.sleep(5)
        except asyncio.CancelledError:
            pass

    # Строим бота с прокси для Telegram API
    builder = ApplicationBuilder().token(bot_token)
    if PROXY_URL:
        builder = builder.proxy(PROXY_URL).get_updates_proxy(PROXY_URL)
    app = builder.build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("files", cmd_files))
    app.add_handler(CommandHandler("output", cmd_output))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message)
    )

    logger.info(f"[{agent.name}] Бот создан (proxy={bool(PROXY_URL)})")
    return app
