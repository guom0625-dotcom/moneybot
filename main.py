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
from handlers import watch as watch_handlers
from handlers.ai import ai_command
from handlers.command import help_command, start_command
from handlers.message import analyze_message
from monitor import scheduler
from monitor.store import WatchStore

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

PRICE_CHECK_INTERVAL_SEC = 300  # 5 minutes


def main() -> None:
    cfg = load()
    store = WatchStore(cfg.data_dir / "watches.json")

    app = Application.builder().token(cfg.telegram_bot_token).build()
    app.bot_data["config"] = cfg
    app.bot_data["store"] = store

    only_me = filters.User(user_id=cfg.telegram_chat_id) | filters.Chat(
        chat_id=cfg.telegram_chat_id
    )

    # Basic commands
    app.add_handler(CommandHandler("start", start_command, filters=only_me))
    app.add_handler(CommandHandler("help", help_command, filters=only_me))

    # AI analysis (separate from default ticker query, to save Gemini quota)
    app.add_handler(CommandHandler("ai", ai_command, filters=only_me))
    app.add_handler(CommandHandler("전망", ai_command, filters=only_me))

    # Watch commands (Korean slash commands; Telegram allows unicode)
    app.add_handler(CommandHandler("등록", watch_handlers.register, filters=only_me))
    app.add_handler(CommandHandler("모니터링", watch_handlers.list_watches, filters=only_me))
    app.add_handler(CommandHandler("해제", watch_handlers.unregister, filters=only_me))
    # English aliases for convenience
    app.add_handler(CommandHandler("watch", watch_handlers.register, filters=only_me))
    app.add_handler(CommandHandler("watches", watch_handlers.list_watches, filters=only_me))
    app.add_handler(CommandHandler("unwatch", watch_handlers.unregister, filters=only_me))

    # Free-text analysis
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND & only_me, analyze_message)
    )

    # Periodic price/change check
    app.job_queue.run_repeating(
        scheduler.check_watches,
        interval=PRICE_CHECK_INTERVAL_SEC,
        first=15,
        name="price-check",
    )

    # Restore daily-report jobs from disk
    watch_handlers.restore_daily_jobs(app, store, cfg.telegram_chat_id)

    logger.info(
        "Bot starting (chat_id=%s, watches=%d)",
        cfg.telegram_chat_id,
        len(store.list_all()),
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
