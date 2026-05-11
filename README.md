# MoneyBot

텔레그램으로 종목명을 보내면 차트 + 시세 + 기술적 분석 + 뉴스 기반 AI 전망을 응답하는 1인용 봇.

## 지원 종목
- 한국 주식: `삼성전자`, `005930` (KRX 상장 전체)
- 미국 주식: `AAPL`, `TSLA`
- 코인 (Upbit KRW 마켓): `BTC`, `ETH`, `XRP` 등

## 설치

```bash
# 1. 의존성 설치
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 2. (Termux/Ubuntu) 한글 폰트 설치 — 차트 한글 깨짐 방지
sudo apt install -y fonts-nanum

# 3. 환경변수 설정
cp .env.example .env
# 에디터로 .env 열어서 키값 채우기
```

## 필요한 키

| 키 | 발급처 | 비고 |
|----|--------|------|
| `TELEGRAM_BOT_TOKEN` | [@BotFather](https://t.me/BotFather) | `/newbot` 명령 |
| `TELEGRAM_CHAT_ID` | [@userinfobot](https://t.me/userinfobot) | 본인만 접근 |
| `GEMINI_API_KEY` | [Google AI Studio](https://aistudio.google.com/app/apikey) | 무료 |

## 실행

```bash
python main.py
```

텔레그램에서 봇과 대화 시작 → 종목명 전송 → 분석 응답.

## 명령어

| 명령 | 설명 |
|------|------|
| (종목명만 입력) | 차트 + 시세 + 기술적 지표 (AI 분석 X, 빠름) |
| `/ai <종목>` | Google 검색 기반 AI 뉴스/전망 |
| `/terms` | 기술적 지표·펀더멘털 용어 설명 |
| `/watch <종목> <가격>` | 목표가 도달 알림 (한 번만) |
| `/watch <종목> <pct>%` | 등락률 임계치 도달 알림 (하루 1회) |
| `/watch <종목> 매일 HH:MM` | 정기 리포트 (AI 포함) |
| `/watches` | 등록 목록 |
| `/unwatch <id>` 또는 `/unwatch <종목>` | 모니터링 해제 |
| `/help` | 도움말 |

> Telegram bot API는 슬래시 명령어에 ASCII만 허용해서 한글 명령(/등록 등)은 등록할 수 없습니다.

기본 종목 입력은 AI를 호출하지 않아 빠르고 Gemini 쿼터를 아낍니다.
가격/등락률은 5분마다 자동 체크됩니다. 정기 리포트는 KST 기준.

## Termux 상시 실행

```bash
# 절전 방지
termux-wake-lock

# 백그라운드 실행
nohup python main.py > bot.log 2>&1 &
```

## 주의사항

- Yahoo Finance와 pykrx 데이터는 **15~20분 지연**입니다.
- Gemini AI 분석은 참고용입니다. 숫자 할루시네이션을 막기 위해 실제 데이터를 주입하지만, 전망 자체는 추론입니다.
- 모든 응답에는 면책 고지가 포함됩니다.
- 본 봇은 본인의 `TELEGRAM_CHAT_ID`에서 보낸 메시지에만 응답합니다.
