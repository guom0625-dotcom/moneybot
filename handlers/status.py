"""/status — quick health check of the bot.

Reports uptime, integration status (KIS, DART, Sheets), counts, scheduled
job next-run times, and disk usage of data/.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from monitor.store import WatchStore
from services.sheets import PortfolioSheet

logger = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = context.bot_data["config"]
    store: WatchStore = context.bot_data["store"]
    sheet: PortfolioSheet | None = context.bot_data.get("portfolio_sheet")
    started = context.bot_data.get("start_time", time.time())

    lines = ["<b>🤖 봇 상태</b>"]

    # Uptime
    up = int(time.time() - started)
    lines.append(f"\n<b>가동시간</b>")
    lines.append(f"  • 시작: {_fmt_ts(started)}")
    lines.append(f"  • Uptime: {_fmt_duration(up)}")

    # Integrations
    lines.append("\n<b>연동 상태</b>")
    lines.append(_kis_status_line(cfg))
    lines.append(_dart_status_line(cfg))
    lines.append(_sheets_status_line(sheet))
    lines.append(_gemini_status_line(cfg))

    # Counts
    lines.append("\n<b>등록 현황</b>")
    watch_counts = _count_watches(store)
    lines.append(
        f"  • Watches: 가격 {watch_counts['price']}건 · "
        f"등락 {watch_counts['change']}건 · 정기 {watch_counts['daily']}건"
    )
    if sheet is not None:
        try:
            n_pos = len(sheet.read_positions())
            lines.append(f"  • 포트폴리오: {n_pos}개 행")
        except Exception as e:
            lines.append(f"  • 포트폴리오: 읽기 실패 ({type(e).__name__})")

    # Scheduled jobs (next run)
    job_queue = context.application.job_queue
    if job_queue is not None:
        lines.append("\n<b>예약 작업 (다음 실행)</b>")
        for j in sorted(job_queue.jobs(), key=lambda x: x.next_t or datetime.max):
            if j.next_t is None:
                continue
            kst_t = j.next_t.astimezone(KST)
            lines.append(f"  • {j.name}: {kst_t.strftime('%m/%d %H:%M')} KST")

    # Last snapshot
    snap_path = cfg.data_dir / "portfolio_history.json"
    if snap_path.exists():
        try:
            data = json.loads(snap_path.read_text())
            snaps = data.get("snapshots", [])
            if snaps:
                last_date = snaps[-1]["date"]
                lines.append(f"\n<b>최근 스냅샷</b>: {last_date} ({len(snaps)}개 누적)")
        except Exception:
            pass

    # Disk usage of data/
    if cfg.data_dir.exists():
        size = sum(f.stat().st_size for f in cfg.data_dir.rglob("*") if f.is_file())
        lines.append(f"\n<b>data/ 용량</b>: {_fmt_size(size)}")

    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


# --- helpers ---------------------------------------------------------

def _kis_status_line(cfg) -> str:
    if not (cfg.kis_app_key and cfg.kis_app_secret):
        return "  • KIS: ❌ 미설정 (yfinance 폴백 사용 중)"
    cache = cfg.data_dir / "kis_token.json"
    if not cache.exists():
        return f"  • KIS: ⏳ 키 설정됨 (토큰 미발급, env={cfg.kis_env})"
    try:
        data = json.loads(cache.read_text())
        exp = float(data.get("expires_at", 0))
        remaining = exp - time.time()
        if remaining <= 0:
            return f"  • KIS: ⚠️ 토큰 만료됨 (다음 호출 시 재발급, env={cfg.kis_env})"
        return f"  • KIS: ✅ {cfg.kis_env} (토큰 {_fmt_duration(int(remaining))} 남음)"
    except Exception:
        return f"  • KIS: ⚠️ 토큰 캐시 손상 (env={cfg.kis_env})"


def _dart_status_line(cfg) -> str:
    if not cfg.dart_api_key:
        return "  • DART: ❌ 미설정"
    corp_cache = cfg.data_dir / "dart_corpcode.xml"
    if corp_cache.exists():
        size = corp_cache.stat().st_size
        return f"  • DART: ✅ (corp_code 캐시 {_fmt_size(size)})"
    return "  • DART: ✅ (corp_code 미캐시 — 첫 /dart 시 다운로드)"


def _sheets_status_line(sheet) -> str:
    if sheet is None:
        return "  • Google Sheets: ❌ 미설정"
    return "  • Google Sheets: ✅ 연결됨"


def _gemini_status_line(cfg) -> str:
    if not cfg.gemini_api_key:
        return "  • Gemini: ❌ 미설정"
    models = ", ".join(cfg.gemini_models[:3])
    return f"  • Gemini: ✅ {models}"


def _count_watches(store: WatchStore) -> dict[str, int]:
    counts = {"price": 0, "change": 0, "daily": 0}
    try:
        for w in store.list_all():
            if w.type in counts:
                counts[w.type] += 1
    except Exception:
        pass
    return counts


def _fmt_ts(unix: float) -> str:
    return datetime.fromtimestamp(unix, KST).strftime("%Y-%m-%d %H:%M:%S KST")


def _fmt_duration(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        m = seconds // 60
        return f"{m}m {seconds % 60}s"
    if seconds < 86400:
        h = seconds // 3600
        m = (seconds % 3600) // 60
        return f"{h}h {m}m"
    d = seconds // 86400
    h = (seconds % 86400) // 3600
    return f"{d}d {h}h"


def _fmt_size(bytes_: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if bytes_ < 1024:
            return f"{bytes_:.1f}{unit}"
        bytes_ /= 1024
    return f"{bytes_:.1f}TB"
