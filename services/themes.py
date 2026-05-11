"""Investment themes — curated stock baskets for /theme browsing.

Tickers are kept as user-facing strings (Korean name or US ticker) so they
flow through the existing parser → fuzzy match → quote fetch pipeline.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    key: str            # short ASCII key for /theme <key>
    title: str          # display name (Korean OK)
    desc: str           # one-line description
    tickers: tuple[str, ...]


# Order in this list is the order shown by `/theme` (no args).
THEMES: tuple[Theme, ...] = (
    # === 한국 핵심 산업 ===
    Theme("semi", "🔧 반도체", "메모리·파운드리·장비·소재",
          ("삼성전자", "SK하이닉스", "한미반도체", "리노공업", "솔브레인",
           "원익IPS", "주성엔지니어링", "이오테크닉스")),
    Theme("battery", "🔋 2차전지", "셀·소재·장비",
          ("LG에너지솔루션", "삼성SDI", "SK이노베이션", "포스코퓨처엠",
           "에코프로비엠", "엘앤에프", "포스코홀딩스", "엘피케이")),
    Theme("bio", "💊 바이오/제약", "바이오시밀러·신약",
          ("삼성바이오로직스", "셀트리온", "유한양행", "한미약품",
           "녹십자", "SK바이오팜", "에이비엘바이오", "알테오젠")),
    Theme("auto", "🚗 자동차", "완성차·부품·전동화",
          ("현대차", "기아", "현대모비스", "한온시스템", "현대위아", "한국타이어앤테크놀로지")),
    Theme("ship", "🚢 조선", "한국 조선 빅3 + 부품",
          ("HD현대중공업", "한화오션", "삼성중공업", "HD한국조선해양",
           "현대미포조선", "STX엔진")),
    Theme("defense", "🛡 방산/우주", "방위산업·항공우주",
          ("한화에어로스페이스", "한국항공우주", "LIG넥스원", "현대로템",
           "풍산", "쎄트렉아이")),
    Theme("nuclear", "☢ 원자력", "SMR·원전·기자재",
          ("두산에너빌리티", "한전기술", "한전KPS", "비에이치아이",
           "우진엔텍", "효성중공업")),
    Theme("renewable", "🌱 신재생/태양광", "태양광·풍력·ESS",
          ("한화솔루션", "OCI홀딩스", "씨에스윈드", "두산퓨얼셀",
           "신성이엔지", "유니슨")),
    Theme("hydrogen", "💧 수소", "수소차·연료전지·인프라",
          ("두산퓨얼셀", "한화솔루션", "효성중공업", "코오롱인더",
           "에스퓨얼셀", "범한퓨얼셀")),
    Theme("steel", "🏗 철강/소재", "철강·비철금속",
          ("POSCO홀딩스", "현대제철", "고려아연", "동국제강", "세아베스틸지주")),
    Theme("chem", "🧪 화학", "정유·석유화학",
          ("LG화학", "롯데케미칼", "S-Oil", "SK이노베이션", "효성티앤씨", "금호석유")),
    Theme("finance", "🏦 금융", "은행·증권·보험",
          ("KB금융", "신한지주", "하나금융지주", "우리금융지주",
           "메리츠금융지주", "삼성생명", "삼성화재", "한국금융지주")),
    Theme("retail", "🛍 유통/식품", "백화점·이커머스·식품",
          ("신세계", "이마트", "현대백화점", "롯데쇼핑",
           "오뚜기", "농심", "CJ제일제당", "오리온")),
    Theme("game", "🎮 게임", "게임 개발사",
          ("크래프톤", "엔씨소프트", "넷마블", "카카오게임즈", "펄어비스", "위메이드")),
    Theme("ent", "🎬 엔터/콘텐츠", "K-콘텐츠·아이돌",
          ("하이브", "JYP Ent.", "에스엠", "와이지엔터테인먼트",
           "스튜디오드래곤", "CJ ENM")),
    Theme("beauty", "💄 화장품/뷰티", "K-뷰티",
          ("아모레퍼시픽", "LG생활건강", "코스맥스", "한국콜마", "클리오")),
    Theme("telecom", "📱 통신", "이통3사",
          ("SK텔레콤", "KT", "LG유플러스")),
    Theme("construction", "🏢 건설", "대형 건설사",
          ("삼성물산", "현대건설", "DL이앤씨", "GS건설", "대우건설")),
    Theme("robot", "🤖 로봇", "산업·서비스 로봇",
          ("두산로보틱스", "레인보우로보틱스", "로보스타", "에스피지", "유진로봇")),

    # === 글로벌 빅테크 ===
    Theme("us_bigtech", "🇺🇸 미국 빅테크", "MAGMA",
          ("AAPL", "MSFT", "GOOGL", "AMZN", "META")),
    Theme("us_semi", "🇺🇸 미국 반도체", "AI·GPU·파운드리",
          ("NVDA", "AMD", "TSM", "AVGO", "QCOM", "MU", "INTC", "ASML")),
    Theme("ai", "🧠 AI/인공지능", "AI 인프라·모델",
          ("NVDA", "MSFT", "GOOGL", "META", "AMD", "PLTR", "ARM", "SMCI")),
    Theme("ev", "⚡ 전기차 (글로벌)", "Tesla·BYD·중국 EV",
          ("TSLA", "BYDDY", "RIVN", "LCID", "NIO", "XPEV")),
    Theme("cloud", "☁ 클라우드/SaaS", "AWS·Azure·GCP·SaaS",
          ("AMZN", "MSFT", "GOOGL", "ORCL", "CRM", "SNOW", "NET", "DDOG")),
    Theme("crypto", "₿ 암호화폐", "주요 코인",
          ("BTC", "ETH", "SOL", "XRP", "DOGE")),

    # === 한국 ETF (대표) ===
    Theme("krx_etf", "📦 한국 ETF (인기)", "코스피200·미국·테마 ETF",
          ("KODEX 200", "TIGER 미국S&P500", "TIGER 미국나스닥100",
           "KODEX 2차전지산업", "TIGER 미국테크TOP10 INDXX",
           "TIGER 차이나전기차SOLACTIVE")),
)


THEME_BY_KEY: dict[str, Theme] = {t.key: t for t in THEMES}


def list_themes() -> list[Theme]:
    return list(THEMES)


def get_theme(key: str) -> Theme | None:
    return THEME_BY_KEY.get(key.strip().lower())
