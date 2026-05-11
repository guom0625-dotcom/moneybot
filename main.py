"""Telegram bot entry point."""
from __future__ import annotations

import logging
import matplotlib

matplotlib.use("Agg")  # headless: no display required (Termux/server)

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
)

from config import load
from handlers.command import help_command, start_command
from handlers.message import analyze_message

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


def main() -> None:
    cfg = load()

    app = Application.builder().token(cfg.telegram_bot_token).build()
    app.bot_data["config"] = cfg

    only_me = filters.User(user_id=cfg.telegram_chat_id) | filters.Chat(chat_id=cfg.telegram_chat_id)

    app.add_handler(CommandHandler("start", start_command, filters=only_me))
    app.add_handler(CommandHandler("help", help_command, filters=only_me))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND & only_me, analyze_message)
    )

    logger.info("Bot starting (authorized chat_id=%s)", cfg.telegram_chat_id)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
