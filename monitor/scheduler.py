"""Periodic price/change check job — registered with PTB JobQueue."""
from __future__ import annotations

import asyncio
import logging

from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from monitor import checker
from monitor.store import WatchStore

logger = logging.getLogger(__name__)


async def check_watches(context: ContextTypes.DEFAULT_TYPE) -> None:
    store: WatchStore = context.bot_data["store"]
    chat_id = context.bot_data["config"].telegram_chat_id

    watches = store.list_all()
    if not watches:
        return

    # Quote fetching is blocking; run in thread.
    try:
        alerts = await asyncio.to_thread(checker.evaluate_all, watches)
    except Exception:
        logger.exception("Watch evaluation crashed")
        return

    for alert in alerts:
        try:
            await context.bot.send_message(
                chat_id, alert.text, parse_mode=ParseMode.HTML
            )
        except Exception:
            logger.exception("Failed to send alert for watch %s", alert.watch.id)
            continue

        if alert.one_shot:
            store.remove(alert.watch.id)
        else:
            store.update(alert.watch)
