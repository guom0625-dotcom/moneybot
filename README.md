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

| 명령 | 단축 | 설명 |
|------|------|------|
| (종목명만 입력) |  | 차트 + 시세 + 기술적 지표 (AI 분석 X, 빠름) |
| `/ai <종목>` |  | Google 검색 기반 AI 뉴스/전망 |
| `/terms` | `/t` | 기술적 지표·펀더멘털 용어 설명 |
| `/brief` | `/m` | 시장 브리핑 (지수·환율·원자재·오늘 이슈). 매일 08:50 자동 발송 |
| `/theme [키]` | `/th` | 테마별 종목 등락률 (인자 없으면 테마 목록) |
| `/portfolio` | `/pf` 또는 `/p` | 보유 종목 + 수익률 (Google Sheets) |
| `/buy <종목> <수량> [<가격>]` | `/b` | 매수 기록 (가격 생략 시 현재가) |
| `/sell <종목> <수량>` | `/s` | 매도 기록 |
| `/cash [KRW\|USD] <금액>` | `/c` | 예수금 설정 (절대값) — 0이면 삭제 |
| 📸 사진 첨부 |  | 증권사 앱 스크린샷에서 보유 종목 자동 추출 → 확인 후 시트 등록 |
| `/watch <종목> <조건>` | `/w` | 모니터링 등록 (목표가/등락률/정기리포트) |
| `/watches` | `/ws` | 모니터링 목록 |
| `/unwatch <id|종목>` | `/uw` | 모니터링 해제 |
| `/help` |  | 도움말 |

> Telegram bot API는 슬래시 명령어에 ASCII만 허용해서 한글 명령(/등록 등)은 등록할 수 없습니다.

## Google Sheets 포트폴리오 설정 (선택)

1. **Google Cloud Console** ([console.cloud.google.com](https://console.cloud.google.com)) 에서 프로젝트 생성
2. **API 및 서비스 → 라이브러리**에서 `Google Sheets API`, `Google Drive API` 활성화
3. **사용자 인증 정보 → 사용자 인증 정보 만들기 → 서비스 계정** 생성
4. 만든 서비스 계정 → **키 → 새 키 만들기 → JSON** 다운로드 → `credentials.json`으로 프로젝트 루트에 저장
5. **새 구글 스프레드시트 생성**, 시트 URL에서 `/d/` 뒤의 ID 복사 (예: `1A2B3C...`)
6. 스프레드시트의 **공유** 버튼으로 서비스 계정 이메일(`...@...iam.gserviceaccount.com`)을 **편집자**로 추가
7. `.env`에 다음 추가:
   ```
   SPREADSHEET_ID=1A2B3C...
   GOOGLE_SHEETS_CREDENTIALS_PATH=credentials.json
   ```
8. 봇 재시작 → 첫 `/portfolio` 또는 `/buy` 호출 시 자동으로 `Portfolio` 워크시트가 생성됩니다.

스프레드시트에서 직접 행을 추가/수정해도 봇이 읽어들입니다 (Symbol / Quantity / AvgPrice 3개 컬럼만 채우면 됨).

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
