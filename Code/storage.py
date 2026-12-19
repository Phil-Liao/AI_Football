"""Google Sheets storage for fixtures, predictions, and scores."""

from __future__ import annotations

import atexit
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import gspread
import pandas as pd
from gspread.exceptions import SpreadsheetNotFound


_GOOGLE_SPREADSHEET: gspread.Spreadsheet | None = None
_GOOGLE_SPREADSHEET_LOCK = threading.Lock()
_GOOGLE_WORKSHEETS: dict[tuple[str, str], gspread.Worksheet] = {}
_GOOGLE_WORKSHEETS_LOCK = threading.Lock()
_WORKSHEET_LOCKS: dict[str, threading.RLock] = {}
_WORKSHEET_LOCKS_GUARD = threading.Lock()
_SHEET_VALUES_CACHE_TTL_SECONDS = 10.0
_SHEET_VALUES_CACHE: dict[
    tuple[str, int], tuple[float, list[list[str]]]
] = {}
_SHEET_VALUES_CACHE_LOCK = threading.Lock()
_SHEET_WRITE_BUFFER_SECONDS = 5.0
_PENDING_GOOGLE_SHEET_WRITES: dict[
    tuple[str, int],
    tuple[
        gspread.Spreadsheet,
        gspread.Worksheet,
        pd.DataFrame,
        list[str],
    ],
] = {}
_PENDING_GOOGLE_SHEET_WRITES_LOCK = threading.Lock()
_GOOGLE_SHEET_FLUSH_TIMER: threading.Timer | None = None
_LOGGER = logging.getLogger(__name__)


def _schedule_google_sheet_flush_locked() -> None:
    global _GOOGLE_SHEET_FLUSH_TIMER

    if _GOOGLE_SHEET_FLUSH_TIMER is None:
        _GOOGLE_SHEET_FLUSH_TIMER = threading.Timer(
            _SHEET_WRITE_BUFFER_SECONDS,
            _flush_pending_google_sheet_writes_from_timer,
        )
        _GOOGLE_SHEET_FLUSH_TIMER.daemon = True
        _GOOGLE_SHEET_FLUSH_TIMER.start()


def _flush_pending_google_sheet_writes() -> None:
    global _GOOGLE_SHEET_FLUSH_TIMER

    with _PENDING_GOOGLE_SHEET_WRITES_LOCK:
        timer = _GOOGLE_SHEET_FLUSH_TIMER
        _GOOGLE_SHEET_FLUSH_TIMER = None
        if timer is not None:
            timer.cancel()
        pending = _PENDING_GOOGLE_SHEET_WRITES.copy()
        _PENDING_GOOGLE_SHEET_WRITES.clear()

    if not pending:
        return

    grouped_requests: dict[str, tuple[gspread.Spreadsheet, list[dict[str, Any]]]] = {}
    for _key, (spreadsheet, worksheet, frame, _columns) in pending.items():
        group = grouped_requests.setdefault(
            spreadsheet.id,
            (spreadsheet, []),
        )
        group[1].extend(_google_sheet_update_requests(worksheet, frame))

    try:
        for spreadsheet, requests in grouped_requests.values():
            spreadsheet.batch_update({"requests": requests})
    except Exception:
        with _PENDING_GOOGLE_SHEET_WRITES_LOCK:
            for key, write in pending.items():
                _PENDING_GOOGLE_SHEET_WRITES.setdefault(key, write)
            _schedule_google_sheet_flush_locked()
        raise


def _flush_pending_google_sheet_writes_from_timer() -> None:
    try:
        _flush_pending_google_sheet_writes()
    except Exception:
        _LOGGER.exception("Could not flush buffered Google Sheets writes")


atexit.register(_flush_pending_google_sheet_writes_from_timer)


def _queue_google_sheet_write(
    spreadsheet: gspread.Spreadsheet,
    worksheet: gspread.Worksheet,
    frame: pd.DataFrame,
    columns: list[str],
) -> None:
    key = (worksheet.spreadsheet_id, worksheet.id)
    with _PENDING_GOOGLE_SHEET_WRITES_LOCK:
        _PENDING_GOOGLE_SHEET_WRITES[key] = (
            spreadsheet,
            worksheet,
            frame.copy(deep=True),
            columns.copy(),
        )
        _schedule_google_sheet_flush_locked()
    _invalidate_google_sheet_cache(worksheet)


def _google_sheet_values(
    worksheet: gspread.Worksheet, *, force_refresh: bool = False
) -> list[list[str]]:
    key = (worksheet.spreadsheet_id, worksheet.id)
    with _SHEET_VALUES_CACHE_LOCK:
        now = time.monotonic()
        cached = _SHEET_VALUES_CACHE.get(key)
        if (
            not force_refresh
            and cached is not None
            and now - cached[0] < _SHEET_VALUES_CACHE_TTL_SECONDS
        ):
            return [row.copy() for row in cached[1]]

        values = worksheet.get_all_values()
        copied_values = [row.copy() for row in values]
        _SHEET_VALUES_CACHE[key] = (time.monotonic(), copied_values)
        return [row.copy() for row in copied_values]


def _invalidate_google_sheet_cache(worksheet: gspread.Worksheet) -> None:
    key = (worksheet.spreadsheet_id, worksheet.id)
    with _SHEET_VALUES_CACHE_LOCK:
        _SHEET_VALUES_CACHE.pop(key, None)


def _worksheet_lock(worksheet_title: str) -> threading.RLock:
    with _WORKSHEET_LOCKS_GUARD:
        return _WORKSHEET_LOCKS.setdefault(worksheet_title, threading.RLock())


def _google_spreadsheet() -> gspread.Spreadsheet:
    global _GOOGLE_SPREADSHEET

    credentials_value = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
    if not credentials_value:
        raise RuntimeError(
            "Google Sheets storage requires GOOGLE_SERVICE_ACCOUNT_JSON."
        )

    with _GOOGLE_SPREADSHEET_LOCK:
        if _GOOGLE_SPREADSHEET is None:
            credentials_path = Path(credentials_value)
            if credentials_value.lstrip().startswith("{"):
                credentials_info = json.loads(credentials_value)
            elif credentials_path.is_file():
                credentials_info = json.loads(
                    credentials_path.read_text(encoding="utf-8")
                )
            else:
                raise ValueError(
                    "GOOGLE_SERVICE_ACCOUNT_JSON must contain service-account "
                    "JSON or the path to a JSON file"
                )
            if not isinstance(credentials_info, dict):
                raise ValueError("GOOGLE_SERVICE_ACCOUNT_JSON must contain a JSON object")

            client = gspread.service_account_from_dict(credentials_info)
            try:
                _GOOGLE_SPREADSHEET = client.open("touchline")
            except SpreadsheetNotFound as error:
                raise RuntimeError(
                    "Could not find the touchline spreadsheet. Share it with "
                    "the service-account email in GOOGLE_SERVICE_ACCOUNT_JSON."
                ) from error

    return _GOOGLE_SPREADSHEET


class GoogleSheetsStorage:
    """Read and update a worksheet in the configured touchline spreadsheet."""

    def __init__(self, worksheet_title: str) -> None:
        self.worksheet_title = worksheet_title
        self._lock = _worksheet_lock(worksheet_title)

    def _write_frame(self, frame: pd.DataFrame) -> None:
        spreadsheet = _google_spreadsheet()
        worksheet = self._google_worksheet(spreadsheet, list(frame.columns))
        _queue_google_sheet_write(
            spreadsheet,
            worksheet,
            frame,
            list(frame.columns),
        )

    def _read_frame(
        self, columns: list[str], *, force_remote_refresh: bool = False
    ) -> pd.DataFrame:
        spreadsheet = _google_spreadsheet()
        _flush_pending_google_sheet_writes()
        worksheet = self._google_worksheet(spreadsheet, columns)
        values = _google_sheet_values(
            worksheet,
            force_refresh=force_remote_refresh,
        )
        if not values:
            return pd.DataFrame(columns=columns)
        if not any(value.strip() for value in values[0]):
            if any(value.strip() for row in values[1:] for value in row):
                raise ValueError(
                    f"Worksheet {worksheet.title!r} contains data but has no header row"
                )
            return pd.DataFrame(columns=columns)

        headers = values[0]
        missing_columns = set(columns).difference(headers)
        if missing_columns:
            missing = ", ".join(sorted(missing_columns))
            raise ValueError(
                f"Worksheet {worksheet.title!r} is missing expected "
                f"column(s): {missing}"
            )
        rows = [
            (row + [""] * len(headers))[:len(headers)]
            for row in values[1:]
        ]
        return pd.DataFrame(rows, columns=headers).reindex(columns=columns)

    def _google_worksheet(
        self, spreadsheet: gspread.Spreadsheet, columns: list[str]
    ) -> gspread.Worksheet:
        key = (spreadsheet.id, self.worksheet_title)
        with _GOOGLE_WORKSHEETS_LOCK:
            worksheet = _GOOGLE_WORKSHEETS.get(key)
            if worksheet is None:
                for existing_worksheet in spreadsheet.worksheets():
                    _GOOGLE_WORKSHEETS[
                        (spreadsheet.id, existing_worksheet.title)
                    ] = existing_worksheet
                worksheet = _GOOGLE_WORKSHEETS.get(key)
                if worksheet is None:
                    worksheet = spreadsheet.add_worksheet(
                        title=self.worksheet_title,
                        rows=1000,
                        cols=max(len(columns), 1),
                    )
                _GOOGLE_WORKSHEETS[key] = worksheet
            return worksheet

    @staticmethod
    def _cell_value(value: Any) -> Any:
        if pd.isna(value):
            return ""
        if hasattr(value, "item"):
            value = value.item()
        if isinstance(value, (str, int, float, bool)):
            return value
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)


def _google_sheet_update_requests(
    worksheet: gspread.Worksheet, frame: pd.DataFrame
) -> list[dict[str, Any]]:
    columns = list(frame.columns)
    values = [columns]
    values.extend(
        [
            GoogleSheetsStorage._cell_value(value)
            for value in row
        ]
        for row in frame.itertuples(index=False, name=None)
    )
    row_count = max(worksheet.row_count, len(values), 1)
    col_count = max(worksheet.col_count, len(columns), 1)
    requests: list[dict[str, Any]] = []

    if row_count != worksheet.row_count or col_count != worksheet.col_count:
        requests.append(
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": worksheet.id,
                        "gridProperties": {
                            "rowCount": row_count,
                            "columnCount": col_count,
                        },
                    },
                    "fields": "gridProperties.rowCount,gridProperties.columnCount",
                }
            }
        )

    requests.append(
        {
            "updateCells": {
                "range": {
                    "sheetId": worksheet.id,
                    "startRowIndex": 0,
                    "startColumnIndex": 0,
                    "endRowIndex": row_count,
                    "endColumnIndex": col_count,
                },
                "fields": "userEnteredValue",
            }
        }
    )

    rows = []
    for row in values:
        cells = []
        for value in row:
            if isinstance(value, bool):
                entered_value = {"boolValue": value}
            elif isinstance(value, (int, float)):
                entered_value = {"numberValue": value}
            elif value == "":
                entered_value = None
            else:
                entered_value = {"stringValue": str(value)}
            cells.append(
                {"userEnteredValue": entered_value}
                if entered_value is not None
                else {}
            )
        rows.append({"values": cells})

    requests.append(
        {
            "updateCells": {
                "range": {
                    "sheetId": worksheet.id,
                    "startRowIndex": 0,
                    "startColumnIndex": 0,
                    "endRowIndex": len(values),
                    "endColumnIndex": max(len(columns), 1),
                },
                "rows": rows,
                "fields": "userEnteredValue",
            }
        }
    )
    return requests


class FixtureStorage(GoogleSheetsStorage):
    """Store and retrieve Premier League fixtures."""

    COLUMNS = [
        "match_id", "match_date", "league", "home_team", "away_team",
        "home_score", "away_score", "status", "raw_match",
    ]

    def __init__(self) -> None:
        super().__init__("data")

    def save_matchday(self, matches: list[dict[str, Any]]) -> pd.DataFrame:
        """Replace the stored fixture list with ``matches``."""
        frame = pd.DataFrame([self._normalize(match) for match in matches], columns=self.COLUMNS)
        with self._lock:
            self._write_frame(frame)
        return frame

    def merge_matchday(self, matches: list[dict[str, Any]]) -> pd.DataFrame:
        """Replace matching fixture IDs and preserve other stored fixtures."""
        incoming = pd.DataFrame([self._normalize(match) for match in matches], columns=self.COLUMNS)
        with self._lock:
            existing = self._read_frame(
                self.COLUMNS,
                force_remote_refresh=True,
            )
            if incoming.empty:
                return existing

            incoming_ids = incoming["match_id"].astype("string").fillna("")
            if not existing.empty:
                existing_ids = existing["match_id"].astype("string").fillna("")
                existing = existing.loc[~existing_ids.isin(incoming_ids)].copy()

            combined = pd.concat([existing, incoming], ignore_index=True)
            combined = combined.reindex(columns=self.COLUMNS)
            self._write_frame(combined)
            return combined

    def load_matchday(self) -> pd.DataFrame:
        """Load fixtures without exposing partial CSV writes."""
        with self._lock:
            return self._load_frame_unlocked()

    def _load_frame_unlocked(self) -> pd.DataFrame:
        return self._read_frame(self.COLUMNS)

    @staticmethod
    def _normalize(match: dict[str, Any]) -> dict[str, Any]:
        league = match.get("league", {})
        home = match.get("home_team", {})
        away = match.get("away_team", {})
        score = match.get("score", {})
        return {
            "match_id": match.get("match_id", match.get("id", "")),
            "match_date": match.get("match_date", match.get("date", "")),
            "league": league.get("name", "") if isinstance(league, dict) else league,
            "home_team": home.get("team_name", home.get("name", "")) if isinstance(home, dict) else home,
            "away_team": away.get("team_name", away.get("name", "")) if isinstance(away, dict) else away,
            "home_score": score.get("home", "") if isinstance(score, dict) else "",
            "away_score": score.get("away", "") if isinstance(score, dict) else "",
            "status": match.get("status", ""),
            "raw_match": json.dumps(match, separators=(",", ":"), default=str),
        }


class PredictionStorage(GoogleSheetsStorage):
    """Store model predictions with match/model/prompt upsert semantics."""

    COLUMNS = [
        "match_id", "match_date", "home_team", "away_team", "model",
        "prediction", "prompt_version", "status", "created_at",
    ]

    def __init__(self) -> None:
        super().__init__("predictions")

    def save_prediction(self, prediction: dict[str, Any]) -> pd.DataFrame:
        return self.save_predictions([prediction])

    def save_predictions(self, predictions: list[dict[str, Any]]) -> pd.DataFrame:
        incoming = pd.DataFrame([self._normalize(row) for row in predictions], columns=self.COLUMNS)
        if incoming.empty:
            return self.load_predictions()

        keys = ["match_id", "model", "prompt_version"]
        with self._lock:
            existing = self._read_frame(
                self.COLUMNS,
                force_remote_refresh=True,
            )
            if not existing.empty:
                existing_keys = existing[keys].astype("string").fillna("").agg("\x1f".join, axis=1)
                incoming_keys = incoming[keys].astype("string").fillna("").agg("\x1f".join, axis=1)
                existing = existing.loc[~existing_keys.isin(incoming_keys)].copy()

            combined = pd.concat([existing, incoming], ignore_index=True).reindex(columns=self.COLUMNS)
            self._write_frame(combined)
            return combined

    def load_predictions(self) -> pd.DataFrame:
        with self._lock:
            return self._load_frame_unlocked()

    def _load_frame_unlocked(self) -> pd.DataFrame:
        return self._read_frame(self.COLUMNS)

    @staticmethod
    def _normalize(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "match_id": str(row.get("match_id", "")),
            "match_date": row.get("match_date", ""),
            "home_team": row.get("home_team", ""),
            "away_team": row.get("away_team", ""),
            "model": row.get("model", ""),
            "prediction": row.get("prediction", ""),
            "prompt_version": str(row.get("prompt_version", "")),
            "status": row.get("status", "stored"),
            "created_at": row.get("created_at") or datetime.now(timezone.utc).isoformat(),
        }


class ScoreStorage(GoogleSheetsStorage):
    """Store one immutable score row per match/model/prompt combination."""

    COLUMNS = [
        "match_id", "match_date", "home_team", "away_team", "model",
        "prompt_version", "prediction", "actual_outcome", "points",
        "status", "scored_at",
    ]

    def __init__(self) -> None:
        super().__init__("scores")

    def save_scores(self, scores: list[dict[str, Any]]) -> pd.DataFrame:
        incoming = pd.DataFrame([self._normalize(row) for row in scores], columns=self.COLUMNS)
        if incoming.empty:
            return self.load_scores()

        keys = ["match_id", "model", "prompt_version"]
        with self._lock:
            existing = self._read_frame(self.COLUMNS)
            new_scores = self._new_scores(existing, incoming, keys)
            if new_scores.empty:
                return existing

            existing = self._read_frame(
                self.COLUMNS,
                force_remote_refresh=True,
            )
            new_scores = self._new_scores(existing, incoming, keys)
            if new_scores.empty:
                return existing

            combined = pd.concat(
                [existing, new_scores], ignore_index=True
            ).reindex(columns=self.COLUMNS)
            self._write_frame(combined)
            return combined

    @staticmethod
    def _new_scores(
        existing: pd.DataFrame,
        incoming: pd.DataFrame,
        keys: list[str],
    ) -> pd.DataFrame:
        if existing.empty:
            return incoming

        existing_keys = existing[keys].astype("string").fillna("").agg("\x1f".join, axis=1)
        incoming_keys = incoming[keys].astype("string").fillna("").agg("\x1f".join, axis=1)
        return incoming.loc[~incoming_keys.isin(existing_keys)].copy()

    def load_scores(self) -> pd.DataFrame:
        with self._lock:
            return self._load_frame_unlocked()

    def _load_frame_unlocked(self) -> pd.DataFrame:
        return self._read_frame(self.COLUMNS)

    @staticmethod
    def _normalize(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "match_id": str(row.get("match_id", "")),
            "match_date": row.get("match_date", ""),
            "home_team": row.get("home_team", ""),
            "away_team": row.get("away_team", ""),
            "model": row.get("model", ""),
            "prompt_version": str(row.get("prompt_version", "")),
            "prediction": row.get("prediction", ""),
            "actual_outcome": row.get("actual_outcome", ""),
            "points": int(row.get("points", 0)),
            "status": row.get("status", "scored"),
            "scored_at": row.get("scored_at") or datetime.now(timezone.utc).isoformat(),
        }
