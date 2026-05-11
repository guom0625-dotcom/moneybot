"""Google Sheets-backed portfolio store.

Sheet schema (worksheet name = "Portfolio"):
  Row 1 (header): Symbol | Quantity | AvgPrice | Currency | CurrentPrice | Value | PnL | PnL% | UpdatedAt

User-editable: Symbol (free text — name/code/ticker), Quantity, AvgPrice
Bot-managed:   Currency (auto), CurrentPrice, Value, PnL, PnL%, UpdatedAt
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

WORKSHEET_NAME = "Portfolio"
HEADERS = [
    "Symbol",
    "Quantity",
    "AvgPrice",
    "Currency",
    "CurrentPrice",
    "Value",
    "PnL",
    "PnL%",
    "UpdatedAt",
]


@dataclass
class Position:
    row: int           # 1-indexed sheet row (2 = first data row)
    symbol_text: str   # raw symbol the user entered
    quantity: float
    avg_price: float
    currency: str | None = None
    current_price: float | None = None
    value: float | None = None
    pnl: float | None = None
    pnl_pct: float | None = None


class PortfolioSheet:
    def __init__(self, credentials_path: str, spreadsheet_id: str):
        self.credentials_path = credentials_path
        self.spreadsheet_id = spreadsheet_id
        self._client = None
        self._sheet = None

    # --- gspread plumbing -------------------------------------------

    def _connect(self):
        if self._sheet is not None:
            return self._sheet
        if not Path(self.credentials_path).exists():
            raise RuntimeError(
                f"Google 서비스 계정 파일이 없습니다: {self.credentials_path}"
            )
        import gspread
        from google.oauth2.service_account import Credentials

        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ]
        creds = Credentials.from_service_account_file(
            self.credentials_path, scopes=scopes
        )
        self._client = gspread.authorize(creds)
        spreadsheet = self._client.open_by_key(self.spreadsheet_id)
        try:
            self._sheet = spreadsheet.worksheet(WORKSHEET_NAME)
        except Exception:
            # First-time setup: create the worksheet with headers.
            self._sheet = spreadsheet.add_worksheet(
                title=WORKSHEET_NAME, rows=100, cols=len(HEADERS)
            )
            self._sheet.update("A1", [HEADERS])
        else:
            # Ensure header row exists / matches.
            current = self._sheet.row_values(1)
            if current[: len(HEADERS)] != HEADERS:
                self._sheet.update("A1", [HEADERS])
        return self._sheet

    # --- read --------------------------------------------------------

    def read_positions(self) -> list[Position]:
        sheet = self._connect()
        rows = sheet.get_all_values()
        if not rows:
            return []
        out: list[Position] = []
        for idx, row in enumerate(rows[1:], start=2):
            if len(row) < 3:
                continue
            symbol = row[0].strip()
            if not symbol:
                continue
            try:
                qty = _parse_number(row[1])
                avg = _parse_number(row[2])
            except ValueError:
                logger.warning("Row %d has invalid numbers: %r", idx, row[:3])
                continue
            out.append(
                Position(row=idx, symbol_text=symbol, quantity=qty, avg_price=avg)
            )
        return out

    # --- write -------------------------------------------------------

    def update_quotes(self, positions: list[Position]) -> None:
        if not positions:
            return
        sheet = self._connect()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        # Build batch updates: D{row}:I{row} for each position
        data = []
        for p in positions:
            data.append(
                {
                    "range": f"D{p.row}:I{p.row}",
                    "values": [
                        [
                            p.currency or "",
                            _none_or(p.current_price, _to_num),
                            _none_or(p.value, _to_num),
                            _none_or(p.pnl, _to_num),
                            _none_or(p.pnl_pct, _to_num),
                            now_str,
                        ]
                    ],
                }
            )
        sheet.batch_update(data, value_input_option="USER_ENTERED")

    def find_row_by_symbol(self, symbol_text: str) -> int | None:
        for p in self.read_positions():
            if p.symbol_text == symbol_text:
                return p.row
        return None

    def upsert_position(
        self, symbol_text: str, quantity: float, avg_price: float
    ) -> int:
        sheet = self._connect()
        row = self.find_row_by_symbol(symbol_text)
        if row is None:
            sheet.append_row(
                [symbol_text, quantity, avg_price, "", "", "", "", "", ""],
                value_input_option="USER_ENTERED",
            )
            return self.find_row_by_symbol(symbol_text) or -1
        sheet.update(
            f"A{row}:C{row}",
            [[symbol_text, quantity, avg_price]],
            value_input_option="USER_ENTERED",
        )
        return row

    def delete_row(self, row: int) -> None:
        sheet = self._connect()
        sheet.delete_rows(row)

    def clear_all_data(self) -> None:
        """Delete every data row, keeping the header."""
        sheet = self._connect()
        rows = sheet.get_all_values()
        if len(rows) > 1:
            sheet.delete_rows(2, len(rows))


# --- helpers -----------------------------------------------------------

def _parse_number(s: str) -> float:
    s = (s or "").replace(",", "").strip()
    if not s:
        return 0.0
    return float(s)


def _to_num(v):
    return v


def _none_or(v, fn):
    return "" if v is None else fn(v)
