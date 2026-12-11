"""Thread/process-safe CSV storage for fixtures and predictions."""

from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

import gspread
import pandas as pd
from gspread.exceptions import SpreadsheetNotFound


_THREAD_LOCKS: dict[str, threading.RLock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()
_GOOGLE_SPREADSHEET: gspread.Spreadsheet | None = None
_GOOGLE_SPREADSHEET_LOCK = threading.Lock()
_GOOGLE_WORKSHEETS: dict[tuple[str, str], gspread.Worksheet] = {}
_GOOGLE_WORKSHEETS_LOCK = threading.Lock()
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
        CsvStorage,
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
    for _key, (spreadsheet, worksheet, frame, _storage, _columns) in pending.items():
        group = grouped_requests.setdefault(
            spreadsheet.id,
            (spreadsheet, []),
        )
        group[1].extend(_google_sheet_update_requests(worksheet, frame))

    try:
        for spreadsheet, requests in grouped_requests.values():
            spreadsheet.batch_update({"requests": requests})
        for _key, (_spreadsheet, _worksheet, frame, csv_storage, columns) in pending.items():
            csv_storage._write_sync_hash(frame, columns)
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
    csv_storage: CsvStorage,
    columns: list[str],
) -> None:
    key = (worksheet.spreadsheet_id, worksheet.id)
    with _PENDING_GOOGLE_SHEET_WRITES_LOCK:
        _PENDING_GOOGLE_SHEET_WRITES[key] = (
            spreadsheet,
            worksheet,
            frame.copy(deep=True),
            csv_storage,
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


def _google_spreadsheet() -> gspread.Spreadsheet | None:
    global _GOOGLE_SPREADSHEET

    credentials_value = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
    if not credentials_value:
        return None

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


def _thread_lock(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _THREAD_LOCKS_GUARD:
        return _THREAD_LOCKS.setdefault(key, threading.RLock())


class CsvStorage:
    """Base class for race-safe CSV read and atomic read-modify-write operations."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.lock_path = self.path.with_name(f".{self.path.name}.lock")
        self.sync_state_path = self.path.with_name(f".{self.path.name}.sync.json")
        self._thread_lock = _thread_lock(self.path)

    @contextmanager
    def _lock(self) -> Generator[None, None, None]:
        import fcntl

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._thread_lock:
            with self.lock_path.open("a+") as lock_file:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _atomic_write(self, frame: pd.DataFrame) -> None:
        spreadsheet = _google_spreadsheet()
        worksheet = (
            self._google_worksheet(spreadsheet, list(frame.columns))
            if spreadsheet is not None
            else None
        )
        self._atomic_write_local(frame)
        if spreadsheet is not None and worksheet is not None:
            _queue_google_sheet_write(
                spreadsheet,
                worksheet,
                frame,
                self,
                list(frame.columns),
            )

    def _atomic_write_local(self, frame: pd.DataFrame) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent
        )
        os.close(descriptor)
        temporary_path = Path(temporary_name)
        try:
            frame.to_csv(temporary_path, index=False)
            os.replace(temporary_path, self.path)
        finally:
            temporary_path.unlink(missing_ok=True)

    def _read_csv(
        self, columns: list[str], *, force_remote_refresh: bool = False
    ) -> pd.DataFrame:
        spreadsheet = _google_spreadsheet()
        if spreadsheet is not None:
            _flush_pending_google_sheet_writes()
            worksheet = self._google_worksheet(spreadsheet, columns)
            local_frame = self._read_local_csv(columns)
            local_hash = self._data_hash(local_frame, columns)
            previous_hash = self._read_sync_hash()
            local_is_valid = self._local_csv_has_columns(columns)
            local_changed = (
                local_is_valid
                and (previous_hash is None or local_hash != previous_hash)
            )
            values = _google_sheet_values(
                worksheet,
                force_refresh=force_remote_refresh or local_changed,
            )
            remote_frame = pd.DataFrame(columns=columns)
            if values and any(value.strip() for value in values[0]):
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
                remote_frame = pd.DataFrame(rows, columns=headers).reindex(
                    columns=columns
                )
            elif values and any(
                value.strip()
                for row in values[1:]
                for value in row
            ):
                raise ValueError(
                    f"Worksheet {worksheet.title!r} contains data but has no header row"
                )

            remote_hash = self._data_hash(remote_frame, columns)

            if local_hash == remote_hash:
                if not local_is_valid:
                    self._atomic_write_local(remote_frame)
                self._write_sync_hash(remote_frame, columns)
                return local_frame

            if previous_hash is None:
                if remote_frame.empty and not local_is_valid:
                    _queue_google_sheet_write(
                        spreadsheet,
                        worksheet,
                        remote_frame,
                        self,
                        columns,
                    )
                    self._atomic_write_local(remote_frame)
                    return remote_frame
                if remote_frame.empty:
                    local_wins = True
                elif not local_is_valid:
                    local_wins = False
                else:
                    local_wins = self._local_is_newer(spreadsheet)
            else:
                local_changed = (
                    local_is_valid and local_hash != previous_hash
                )
                remote_changed = remote_hash != previous_hash
                if local_changed and not remote_changed:
                    local_wins = True
                elif remote_changed and not local_changed:
                    local_wins = False
                elif not local_is_valid:
                    local_wins = False
                else:
                    local_wins = self._local_is_newer(spreadsheet)

            if local_wins:
                _queue_google_sheet_write(
                    spreadsheet,
                    worksheet,
                    local_frame,
                    self,
                    columns,
                )
                return local_frame

            self._atomic_write_local(remote_frame)
            self._write_sync_hash(remote_frame, columns)
            return remote_frame

        return self._read_local_csv(columns)

    def _local_is_newer(self, spreadsheet: gspread.Spreadsheet) -> bool:
        local_modified = self.path.stat().st_mtime if self.path.exists() else 0
        remote_modified = pd.Timestamp(spreadsheet.get_lastUpdateTime()).timestamp()
        return local_modified > remote_modified

    def _local_csv_has_columns(self, columns: list[str]) -> bool:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return False
        try:
            local_columns = pd.read_csv(self.path, nrows=0).columns
        except (
            pd.errors.EmptyDataError,
            pd.errors.ParserError,
            UnicodeDecodeError,
            OSError,
        ):
            return False
        return set(columns).issubset(local_columns)

    def _read_local_csv(self, columns: list[str]) -> pd.DataFrame:
        try:
            if not self.path.exists() or self.path.stat().st_size == 0:
                return pd.DataFrame(columns=columns)

            frame = pd.read_csv(self.path, dtype={"match_id": "string"})
        except (
            pd.errors.EmptyDataError,
            pd.errors.ParserError,
            UnicodeDecodeError,
            OSError,
        ):
            return pd.DataFrame(columns=columns)
        return frame.reindex(columns=columns)

    def _google_worksheet(
        self, spreadsheet: gspread.Spreadsheet, columns: list[str]
    ) -> gspread.Worksheet:
        title = self.path.stem
        key = (spreadsheet.id, title)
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
                        title=title,
                        rows=1000,
                        cols=max(len(columns), 1),
                    )
                _GOOGLE_WORKSHEETS[key] = worksheet
            return worksheet

    @classmethod
    def _data_hash(cls, frame: pd.DataFrame, columns: list[str]) -> str:
        rows = [
            [str(cls._cell_value(value)) for value in row]
            for row in frame.reindex(columns=columns).itertuples(
                index=False, name=None
            )
        ]
        data = json.dumps(
            [columns, *rows],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(data).hexdigest()

    def _read_sync_hash(self) -> str | None:
        if not self.sync_state_path.exists():
            return None
        state = json.loads(self.sync_state_path.read_text(encoding="utf-8"))
        data_hash = state.get("data_hash")
        if not isinstance(data_hash, str):
            raise ValueError(f"Invalid CSV sync state in {self.sync_state_path}")
        return data_hash

    def _write_sync_hash(self, frame: pd.DataFrame, columns: list[str]) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{self.sync_state_path.name}.",
            suffix=".tmp",
            dir=self.sync_state_path.parent,
        )
        os.close(descriptor)
        temporary_path = Path(temporary_name)
        try:
            temporary_path.write_text(
                json.dumps({"data_hash": self._data_hash(frame, columns)}),
                encoding="utf-8",
            )
            os.replace(temporary_path, self.sync_state_path)
        finally:
            temporary_path.unlink(missing_ok=True)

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
            CsvStorage._cell_value(value)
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


class FixtureStorage(CsvStorage):
    """Store and retrieve Premier League fixtures."""

    COLUMNS = [
        "match_id", "match_date", "league", "home_team", "away_team",
        "home_score", "away_score", "status", "raw_match",
    ]

    def __init__(self, path: str | Path | None = None) -> None:
        fixture_path = Path(path) if path is not None else Path(__file__).with_name("data.csv")
        super().__init__(fixture_path)

    def save_matchday(self, matches: list[dict[str, Any]]) -> pd.DataFrame:
        """Replace the stored fixture list with ``matches``."""
        frame = pd.DataFrame([self._normalize(match) for match in matches], columns=self.COLUMNS)
        with self._lock():
            self._atomic_write(frame)
        return frame

    def merge_matchday(self, matches: list[dict[str, Any]]) -> pd.DataFrame:
        """Replace matching fixture IDs and preserve other stored fixtures."""
        incoming = pd.DataFrame([self._normalize(match) for match in matches], columns=self.COLUMNS)
        with self._lock():
            existing = self._read_csv(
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
            self._atomic_write(combined)
            return combined

    def load_matchday(self) -> pd.DataFrame:
        """Load fixtures without exposing partial CSV writes."""
        with self._lock():
            return self._load_frame_unlocked()

    def _load_frame_unlocked(self) -> pd.DataFrame:
        return self._read_csv(self.COLUMNS)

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


class PredictionStorage(CsvStorage):
    """Store model predictions with match/model/prompt upsert semantics."""

    COLUMNS = [
        "match_id", "match_date", "home_team", "away_team", "model",
        "prediction", "prompt_version", "status", "created_at",
    ]

    def __init__(self, path: str | Path | None = None) -> None:
        prediction_path = Path(path) if path is not None else Path(__file__).with_name("predictions.csv")
        super().__init__(prediction_path)

    def save_prediction(self, prediction: dict[str, Any]) -> pd.DataFrame:
        return self.save_predictions([prediction])

    def save_predictions(self, predictions: list[dict[str, Any]]) -> pd.DataFrame:
        incoming = pd.DataFrame([self._normalize(row) for row in predictions], columns=self.COLUMNS)
        if incoming.empty:
            return self.load_predictions()

        keys = ["match_id", "model", "prompt_version"]
        with self._lock():
            existing = self._read_csv(
                self.COLUMNS,
                force_remote_refresh=True,
            )
            if not existing.empty:
                existing_keys = existing[keys].astype("string").fillna("").agg("\x1f".join, axis=1)
                incoming_keys = incoming[keys].astype("string").fillna("").agg("\x1f".join, axis=1)
                existing = existing.loc[~existing_keys.isin(incoming_keys)].copy()

            combined = pd.concat([existing, incoming], ignore_index=True).reindex(columns=self.COLUMNS)
            self._atomic_write(combined)
            return combined

    def load_predictions(self) -> pd.DataFrame:
        with self._lock():
            return self._load_frame_unlocked()

    def _load_frame_unlocked(self) -> pd.DataFrame:
        return self._read_csv(self.COLUMNS)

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


class ScoreStorage(CsvStorage):
    """Store one immutable score row per match/model/prompt combination."""

    COLUMNS = [
        "match_id", "match_date", "home_team", "away_team", "model",
        "prompt_version", "prediction", "actual_outcome", "points",
        "status", "scored_at",
    ]

    def __init__(self, path: str | Path | None = None) -> None:
        score_path = Path(path) if path is not None else Path(__file__).with_name("scores.csv")
        super().__init__(score_path)

    def save_scores(self, scores: list[dict[str, Any]]) -> pd.DataFrame:
        incoming = pd.DataFrame([self._normalize(row) for row in scores], columns=self.COLUMNS)
        if incoming.empty:
            return self.load_scores()

        keys = ["match_id", "model", "prompt_version"]
        with self._lock():
            existing = self._read_csv(self.COLUMNS)
            new_scores = self._new_scores(existing, incoming, keys)
            if new_scores.empty:
                return existing

            existing = self._read_csv(
                self.COLUMNS,
                force_remote_refresh=True,
            )
            new_scores = self._new_scores(existing, incoming, keys)
            if new_scores.empty:
                return existing

            combined = pd.concat(
                [existing, new_scores], ignore_index=True
            ).reindex(columns=self.COLUMNS)
            self._atomic_write(combined)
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
        with self._lock():
            return self._load_frame_unlocked()

    def _load_frame_unlocked(self) -> pd.DataFrame:
        return self._read_csv(self.COLUMNS)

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
