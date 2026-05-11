"""Slash command handlers."""
from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "👋 안녕하세요! 종목 분석 봇입니다.\n\n"
        "▶ 종목명/티커를 보내면 차트 + 시세 + 지표를 보여드립니다.\n"
        "  예: 삼성전자 / 005930 / AAPL / BTC\n\n"
        "▶ AI 뉴스 기반 전망: /ai <종목>\n\n"
        "/help 로 전체 사용법을 볼 수 있습니다."
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "📖 사용법  (괄호 안은 단축 명령)\n\n"
        "▶ 즉시 시세 — 종목명/티커만 보내세요\n"
        "  • 삼성전자  /  005930\n"
        "  • AAPL  /  TSLA\n"
        "  • BTC  /  비트코인\n"
        "  → 차트 + 시세 + 기술적 지표\n\n"
        "▶ AI 뉴스 기반 전망\n"
        "  /ai <종목>                           예) /ai 삼성전자\n\n"
        "▶ 용어 설명 (RSI/MACD/PER 등)\n"
        "  /terms  (/t)\n\n"
        "▶ 시장 브리핑\n"
        "  /brief  (/m)                         ← 즉시 (지수·환율·원자재·이슈)\n"
        "  자동 발송: 매일 08:50 KST (BRIEF_TIME 환경변수로 변경)\n\n"
        "▶ 테마 시세\n"
        "  /theme  (/th)                        ← 사용 가능 테마 목록\n"
        "  /theme <키>  예) /theme semi          ← 해당 테마 종목 등락률\n\n"
        "▶ 포트폴리오 (Google Sheets 연동 시)\n"
        "  /portfolio  (/pf, /p)                ← 보유 종목 + 수익률\n"
        "  /buy <종목> <수량> [<가격>]  (/b)    ← 매수 (가격 생략 시 현재가)\n"
        "  /sell <종목> <수량>  (/s)            ← 매도\n"
        "  /cash [KRW|USD] <금액>  (/c)         ← 예수금 설정 (절대값)\n"
        "  📸 증권사 앱 스크린샷 첨부            ← 보유 종목 자동 추출 등록\n\n"
        "▶ 모니터링\n"
        "  /watch <종목> <조건>  (/w)\n"
        "    예) /watch 삼성전자 75000           ← 목표가 도달 알림\n"
        "    예) /watch BTC 3%                   ← ±3% 급등락 알림\n"
        "    예) /watch AAPL 매일 09:00          ← 정기 리포트 (AI 포함)\n"
        "  /watches  (/ws)                       ← 등록 목록\n"
        "  /unwatch <id|종목>  (/uw)             ← 해제\n\n"
        "(텔레그램 슬래시 명령어는 영문만 허용)\n\n"
        "⚠️ 모든 정보는 참고용입니다."
    )
