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
    PersistenceInput,
    PicklePersistence,
    filters,
)

from config import load
from handlers import watch as watch_handlers
from handlers.ai import ai_command
from handlers.brief import brief_command, schedule_daily_brief
from handlers.command import help_command, start_command
from handlers.dart import dart_command, schedule_daily_dart
from handlers.diagnose import diagnose_command
from handlers.flows import flows_command
from handlers.history import history_command, schedule_daily_snapshot
from handlers.status import status_command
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
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    store = WatchStore(cfg.data_dir / "watches.json")

    # Persist user_data only — bot_data holds non-pickleable objects (config,
    # gspread client) and is rebuilt from scratch each start anyway.
    persistence = PicklePersistence(
        filepath=str(cfg.data_dir / "bot_state.pickle"),
        store_data=PersistenceInput(
            bot_data=False, chat_data=False, user_data=True, callback_data=False
        ),
    )

    app = (
        Application.builder()
        .token(cfg.telegram_bot_token)
        .persistence(persistence)
        .build()
    )
    import time as _time
    app.bot_data["config"] = cfg
    app.bot_data["store"] = store
    app.bot_data["start_time"] = _time.time()

    # Portfolio (optional — only if Google Sheets is configured)
    if cfg.spreadsheet_id and cfg.google_sheets_credentials_path:
        app.bot_data["portfolio_sheet"] = PortfolioSheet(
            cfg.google_sheets_credentials_path, cfg.spreadsheet_id
        )
        logger.info("Portfolio sheet enabled (id=%s)", cfg.spreadsheet_id)
    else:
        logger.info("Portfolio disabled (SPREADSHEET_ID or credentials not set)")

    # Owner-only filter (write actions: trade, watch, photo import)
    owner_filter = filters.User(user_id=cfg.telegram_chat_id) | filters.Chat(
        chat_id=cfg.telegram_chat_id
    )
    # Read filter (owner + guests): owner-allowed read commands and queries
    allowed_ids = [cfg.telegram_chat_id, *cfg.telegram_guest_ids]
    read_filter = filters.User(user_id=allowed_ids) | filters.Chat(
        chat_id=allowed_ids
    )
    if cfg.telegram_guest_ids:
        logger.info("Guest read-only access enabled for: %s", list(cfg.telegram_guest_ids))

    # Basic commands (read-safe)
    app.add_handler(CommandHandler("start", start_command, filters=read_filter))
    app.add_handler(CommandHandler("help", help_command, filters=read_filter))

    # AI analysis (separate from default ticker query, to save Gemini quota)
    app.add_handler(CommandHandler("ai", ai_command, filters=read_filter))

    # Glossary
    app.add_handler(CommandHandler(["terms", "t"], terms_command, filters=read_filter))

    # Market briefing + theme
    app.add_handler(CommandHandler(["brief", "m"], brief_command, filters=read_filter))
    app.add_handler(CommandHandler(["theme", "th"], theme_command, filters=read_filter))

    # Portfolio — read view available to guests; mutating commands owner-only
    app.add_handler(
        CommandHandler(["portfolio", "pf", "p"], portfolio_command, filters=read_filter)
    )
    app.add_handler(CommandHandler(["buy", "b"], buy_command, filters=owner_filter))
    app.add_handler(CommandHandler(["sell", "s"], sell_command, filters=owner_filter))
    app.add_handler(CommandHandler(["cash", "c"], cash_command, filters=owner_filter))
    app.add_handler(
        CommandHandler(["diagnose", "diag", "dx"], diagnose_command, filters=read_filter)
    )
    app.add_handler(
        CommandHandler(["flows", "fl"], flows_command, filters=read_filter)
    )
    app.add_handler(
        CommandHandler(["dart", "d"], dart_command, filters=read_filter)
    )
    app.add_handler(
        CommandHandler(["history", "hist"], history_command, filters=read_filter)
    )
    app.add_handler(
        CommandHandler("status", status_command, filters=read_filter)
    )

    # Watch — listing is read-only; add/remove are owner-only.
    # Telegram only allows ASCII slash commands, so Korean names like /등록
    # cannot be registered as commands.
    app.add_handler(CommandHandler(["watch", "w"], watch_handlers.register, filters=owner_filter))
    app.add_handler(
        CommandHandler(["watches", "ws"], watch_handlers.list_watches, filters=read_filter)
    )
    app.add_handler(
        CommandHandler(["unwatch", "uw"], watch_handlers.unregister, filters=owner_filter)
    )

    # Free-text analysis (ticker lookup) — guests allowed
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND & read_filter, analyze_message)
    )

    # Portfolio screenshot import — owner only (mutates the sheet)
    app.add_handler(MessageHandler(filters.PHOTO & owner_filter, photo_handler))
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

    # Daily DART disclosures digest (KST 08:30 — before market open)
    schedule_daily_dart(app)

    # Daily portfolio value snapshot (KST 16:00 — after market close)
    schedule_daily_snapshot(app)

    logger.info(
        "Bot starting (chat_id=%s, watches=%d)",
        cfg.telegram_chat_id,
        len(store.list_all()),
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
