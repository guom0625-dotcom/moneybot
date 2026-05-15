"""/history — portfolio value over time.

Daily 16:00 KST job snapshots total per-currency value into JSON. /history
[N] renders the last N days as a line chart (defaults to 30).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib.pyplot as plt
import matplotlib.dates as mdates

from telegram import Update
from telegram.ext import ContextTypes

from services.portfolio_history import HistoryStore, Snapshot, compute_snapshot
from services.sheets import PortfolioSheet

logger = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")
SNAPSHOT_TIME = "16:00"  # KST, after market close (15:30)
JOB_NAME = "portfolio-snapshot"


# --- /history command ------------------------------------------------

async def history_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    sheet: PortfolioSheet | None = context.bot_data.get("portfolio_sheet")
    if sheet is None:
        await update.message.reply_text(
            "❌ 포트폴리오가 설정되지 않았습니다. (Google Sheets 필요)"
        )
        return

    cfg = context.bot_data["config"]
    args = context.args
    days = 30
    if args and args[0].isdigit():
        days = max(7, min(365, int(args[0])))

    store = _get_store(cfg)
    snapshots = store.load()

    # Always take a fresh snapshot when user asks — gives an immediate point
    # even before the daily job has run.
    status = await update.message.reply_text("📈 포트폴리오 가치 기록 작성 중...")
    try:
        latest = await asyncio.to_thread(_take_and_persist, sheet, store)
    except Exception as e:
        logger.exception("History snapshot failed")
        await status.edit_text(f"❌ 스냅샷 실패: {type(e).__name__}: {e}")
        return

    snapshots = store.load()  # reload with the new one
    if len(snapshots) < 2:
        await status.edit_text(
            f"📈 첫 스냅샷 저장됨 ({latest.date}).\n"
            f"내일부터 매일 16:00 KST에 기록되며, 누적되면 차트가 생성됩니다.\n\n"
            + _format_snapshot_summary(latest)
        )
        return

    cutoff = (datetime.now(KST).date() - timedelta(days=days)).strftime("%Y-%m-%d")
    recent = [s for s in snapshots if s.date >= cutoff]
    if len(recent) < 2:
        recent = snapshots[-2:]

    chart_path = cfg.chart_dir / "portfolio_history.png"
    try:
        await asyncio.to_thread(_render_chart, recent, chart_path)
    except Exception as e:
        logger.exception("Chart render failed")
        await status.edit_text(f"❌ 차트 생성 실패: {type(e).__name__}: {e}")
        return

    caption = _format_change_summary(recent)

    try:
        await status.delete()
    except Exception:
        pass
    with open(chart_path, "rb") as f:
        await update.message.reply_photo(photo=f, caption=caption)


# --- daily snapshot job ---------------------------------------------

async def daily_snapshot_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = context.bot_data["config"]
    sheet: PortfolioSheet | None = context.bot_data.get("portfolio_sheet")
    if sheet is None:
        return
    store = _get_store(cfg)
    try:
        snap = await asyncio.to_thread(_take_and_persist, sheet, store)
        logger.info("Portfolio snapshot taken: %s", snap.date)
    except Exception:
        logger.exception("Daily snapshot job failed")


def schedule_daily_snapshot(application) -> None:
    try:
        hh, mm = map(int, SNAPSHOT_TIME.split(":"))
    except Exception:
        return
    when = time(hh, mm, tzinfo=KST)
    application.job_queue.run_daily(
        callback=daily_snapshot_job, time=when, name=JOB_NAME,
    )
    logger.info("Daily portfolio snapshot scheduled at %s KST", SNAPSHOT_TIME)


# --- helpers ---------------------------------------------------------

def _get_store(cfg) -> HistoryStore:
    return HistoryStore(cfg.data_dir / "portfolio_history.json")


def _take_and_persist(sheet, store: HistoryStore) -> Snapshot:
    snap = compute_snapshot(sheet)
    store.upsert(snap)
    return snap


def _render_chart(snapshots: list[Snapshot], out_path: Path) -> None:
    from services.chart import _ensure_korean_font
    _ensure_korean_font()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Series per currency
    dates = [datetime.strptime(s.date, "%Y-%m-%d") for s in snapshots]
    currencies = sorted({ccy for s in snapshots for ccy in s.by_currency.keys()})

    fig, axes = plt.subplots(
        len(currencies), 1, figsize=(10, 3 * len(currencies)), sharex=True
    )
    if len(currencies) == 1:
        axes = [axes]

    for ax, ccy in zip(axes, currencies):
        totals = [
            (s.by_currency[ccy].total if ccy in s.by_currency else None)
            for s in snapshots
        ]
        stocks = [
            (s.by_currency[ccy].stock_value if ccy in s.by_currency else None)
            for s in snapshots
        ]
        cash = [
            (s.by_currency[ccy].cash if ccy in s.by_currency else None)
            for s in snapshots
        ]
        ax.plot(dates, totals, marker="o", label=f"{ccy} 순자산", linewidth=2)
        ax.plot(dates, stocks, marker=".", linestyle="--", alpha=0.6, label="종목")
        ax.plot(dates, cash, marker=".", linestyle=":", alpha=0.6, label="예수금")
        ax.set_title(f"{ccy} portfolio value")
        ax.grid(True, alpha=0.3)
        ax.legend(loc="best", fontsize=8)
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"{x:,.0f}"))

    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(out_path, dpi=110, bbox_inches="tight")
    plt.close(fig)


def _format_snapshot_summary(snap: Snapshot) -> str:
    lines = [f"📅 {snap.date} 시점"]
    for ccy in sorted(snap.by_currency.keys()):
        ct = snap.by_currency[ccy]
        lines.append(
            f"  {ccy}: 종목 {ct.stock_value:,.0f} + 예수금 {ct.cash:,.0f} = "
            f"{ct.total:,.0f}"
        )
    return "\n".join(lines)


def _format_change_summary(snaps: list[Snapshot]) -> str:
    first, last = snaps[0], snaps[-1]
    lines = [f"📈 포트폴리오 추이 ({first.date} → {last.date}, {len(snaps)}개 기록)"]
    for ccy in sorted(last.by_currency.keys()):
        last_total = last.by_currency[ccy].total
        first_total = (
            first.by_currency[ccy].total if ccy in first.by_currency else 0
        )
        diff = last_total - first_total
        pct = (diff / first_total * 100) if first_total else 0
        sign = "+" if diff >= 0 else ""
        lines.append(
            f"  {ccy}: {first_total:,.0f} → {last_total:,.0f} "
            f"({sign}{diff:,.0f}, {pct:+.2f}%)"
        )
    return "\n".join(lines)
