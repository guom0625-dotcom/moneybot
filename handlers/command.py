"""Slash command handlers."""
from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "👋 안녕하세요! 종목 분석 봇입니다.\n\n"
        "종목명이나 티커를 보내주세요:\n"
        "• 한국 주식: 삼성전자, 005930\n"
        "• 미국 주식: AAPL, TSLA\n"
        "• 코인: BTC, ETH\n\n"
        "/help 로 사용법을 볼 수 있습니다."
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "📖 사용법\n\n"
        "그냥 종목을 보내면 분석합니다:\n"
        "  • 삼성전자\n"
        "  • AAPL\n"
        "  • BTC\n\n"
        "응답에는 다음이 포함됩니다:\n"
        "  📊 캔들 차트 (MA + 거래량 + RSI + MACD)\n"
        "  💰 시세 정보\n"
        "  🔍 기술적 분석\n"
        "  🤖 AI 뉴스 기반 전망\n\n"
        "⚠️ 모든 정보는 참고용입니다."
    )
