"""Telegram bot entry point."""
from __future__ import annotations

import logging
import matplotlib

matplotlib.use("Agg")  # headless: no display required (Termux/server)

from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from config import load
from handlers import watch as watch_handlers
from handlers.ai import ai_command
from handlers.brief import brief_command, schedule_daily_brief
from handlers.command import help_command, start_command
from handlers.message import analyze_message
from handlers.theme import theme_command
from handlers.photo import (
    CB_CANCEL,
    CB_MERGE,
    CB_REPLACE,
    cancel_callback,
    merge_callback,
    photo_handler,
    replace_callback,
)
from handlers.portfolio import (
    buy_command,
    cash_command,
    portfolio_command,
    sell_command,
)
from handlers.terms import terms_command
from monitor import scheduler
from monitor.store import WatchStore
from services.sheets import PortfolioSheet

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

    # Portfolio (optional — only if Google Sheets is configured)
    if cfg.spreadsheet_id and cfg.google_sheets_credentials_path:
        app.bot_data["portfolio_sheet"] = PortfolioSheet(
            cfg.google_sheets_credentials_path, cfg.spreadsheet_id
        )
        logger.info("Portfolio sheet enabled (id=%s)", cfg.spreadsheet_id)
    else:
        logger.info("Portfolio disabled (SPREADSHEET_ID or credentials not set)")

    only_me = filters.User(user_id=cfg.telegram_chat_id) | filters.Chat(
        chat_id=cfg.telegram_chat_id
    )

    # Basic commands
    app.add_handler(CommandHandler("start", start_command, filters=only_me))
    app.add_handler(CommandHandler("help", help_command, filters=only_me))

    # AI analysis (separate from default ticker query, to save Gemini quota)
    app.add_handler(CommandHandler("ai", ai_command, filters=only_me))

    # Glossary
    app.add_handler(CommandHandler(["terms", "t"], terms_command, filters=only_me))

    # Market briefing + theme
    app.add_handler(CommandHandler(["brief", "m"], brief_command, filters=only_me))
    app.add_handler(CommandHandler(["theme", "th"], theme_command, filters=only_me))

    # Portfolio
    app.add_handler(
        CommandHandler(["portfolio", "pf", "p"], portfolio_command, filters=only_me)
    )
    app.add_handler(CommandHandler(["buy", "b"], buy_command, filters=only_me))
    app.add_handler(CommandHandler(["sell", "s"], sell_command, filters=only_me))
    app.add_handler(CommandHandler(["cash", "c"], cash_command, filters=only_me))

    # Watch commands. Telegram only allows ASCII slash commands,
    # so Korean names like /등록 cannot be registered as commands.
    app.add_handler(CommandHandler(["watch", "w"], watch_handlers.register, filters=only_me))
    app.add_handler(
        CommandHandler(["watches", "ws"], watch_handlers.list_watches, filters=only_me)
    )
    app.add_handler(
        CommandHandler(["unwatch", "uw"], watch_handlers.unregister, filters=only_me)
    )

    # Free-text analysis
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND & only_me, analyze_message)
    )

    # Portfolio screenshot import
    app.add_handler(MessageHandler(filters.PHOTO & only_me, photo_handler))
    app.add_handler(CallbackQueryHandler(replace_callback, pattern=f"^{CB_REPLACE}$"))
    app.add_handler(CallbackQueryHandler(merge_callback, pattern=f"^{CB_MERGE}$"))
    app.add_handler(CallbackQueryHandler(cancel_callback, pattern=f"^{CB_CANCEL}$"))

    # Periodic price/change check
    app.job_queue.run_repeating(
        scheduler.check_watches,
        interval=PRICE_CHECK_INTERVAL_SEC,
        first=15,
        name="price-check",
    )

    # Restore daily-report jobs from disk
    watch_handlers.restore_daily_jobs(app, store, cfg.telegram_chat_id)

    # Daily morning market brief (KST)
    import os
    schedule_daily_brief(app, os.getenv("BRIEF_TIME", "08:50"))

    logger.info(
        "Bot starting (chat_id=%s, watches=%d)",
        cfg.telegram_chat_id,
        len(store.list_all()),
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
