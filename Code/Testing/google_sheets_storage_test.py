import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from gspread.exceptions import WorksheetNotFound

import storage
from storage import PredictionStorage


class FakeWorksheet:
    def __init__(
        self,
        values: list[list[object]] | None = None,
        *,
        title: str = "events",
    ) -> None:
        self.values = values or []
        self.title = title
        self.id = 1
        self.spreadsheet_id = ""
        self.row_count = 1000
        self.col_count = 26
        self.read_count = 0

    def get_all_values(self) -> list[list[str]]:
        self.read_count += 1
        return [[str(value) for value in row] for row in self.values]

    def resize(self, *, rows: int, cols: int) -> None:
        self.row_count = rows
        self.col_count = cols

    def clear(self) -> None:
        self.values = []

    def update(
        self,
        *,
        values: list[list[object]],
        range_name: str,
        value_input_option: str,
    ) -> None:
        if range_name != "A1" or value_input_option != "RAW":
            raise AssertionError("Unexpected worksheet update options")
        self.values = values


class FakeSpreadsheet:
    def __init__(
        self,
        worksheets: dict[str, FakeWorksheet] | None = None,
        *,
        modified_time: datetime | None = None,
    ) -> None:
        self.worksheets = worksheets or {}
        self.modified_time = modified_time or datetime.now(timezone.utc)
        self.id = str(id(self))
        for worksheet in self.worksheets.values():
            worksheet.spreadsheet_id = self.id

    def worksheet(self, title: str) -> FakeWorksheet:
        if title not in self.worksheets:
            raise WorksheetNotFound(title)
        return self.worksheets[title]

    def get_lastUpdateTime(self) -> str:
        return self.modified_time.isoformat()

    def add_worksheet(self, *, title: str, rows: int, cols: int) -> FakeWorksheet:
        if rows < 1 or cols < 1:
            raise AssertionError("Worksheet dimensions must be positive")
        worksheet = FakeWorksheet(title=title)
        worksheet.spreadsheet_id = self.id
        self.worksheets[title] = worksheet
        return worksheet


class FakeGoogleClient:
    def __init__(self, spreadsheet: FakeSpreadsheet) -> None:
        self.spreadsheet = spreadsheet
        self.opened_title: str | None = None

    def open(self, title: str) -> FakeSpreadsheet:
        self.opened_title = title
        return self.spreadsheet


class GoogleSheetsStorageTests(unittest.TestCase):
    def _google_client_patches(self, spreadsheet: FakeSpreadsheet):
        client = FakeGoogleClient(spreadsheet)
        return (
            patch.dict(
                os.environ,
                {"GOOGLE_SERVICE_ACCOUNT_JSON": '{"type":"service_account"}'},
            ),
            patch.object(storage, "_GOOGLE_SPREADSHEET", None),
            patch.object(
                storage.gspread,
                "service_account_from_dict",
                return_value=client,
            ),
            client,
        )

    def test_empty_tab_is_seeded_from_local_csv(self) -> None:
        spreadsheet = FakeSpreadsheet()
        env_patch, cache_patch, auth_patch, client = self._google_client_patches(
            spreadsheet
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            env_patch,
            cache_patch,
            auth_patch,
        ):
            path = Path(directory) / "events.csv"
            pd.DataFrame([{"id": "1", "value": "local"}]).to_csv(
                path, index=False
            )

            frame = storage.CsvStorage(path)._read_csv(["id", "value"])

            self.assertEqual(frame.to_dict("records"), [{"id": 1, "value": "local"}])
            self.assertEqual(client.opened_title, "touchline")
            self.assertEqual(
                spreadsheet.worksheets["events"].values,
                [["id", "value"], [1, "local"]],
            )

    def test_existing_sheet_is_read_and_writes_update_it_and_local_csv(self) -> None:
        worksheet = FakeWorksheet([["id", "value"], ["2", "from sheet"]])
        worksheet.row_count = 1
        worksheet.col_count = 1
        spreadsheet = FakeSpreadsheet(
            {"events": worksheet},
            modified_time=datetime.now(timezone.utc) + timedelta(days=1),
        )
        env_patch, cache_patch, auth_patch, client = self._google_client_patches(
            spreadsheet
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            env_patch,
            cache_patch,
            auth_patch,
        ):
            path = Path(directory) / "events.csv"
            pd.DataFrame([{"id": "1", "value": "stale"}]).to_csv(
                path, index=False
            )
            csv_storage = storage.CsvStorage(path)

            loaded = csv_storage._read_csv(["id", "value"])
            self.assertEqual(
                pd.read_csv(path).to_dict("records"),
                [{"id": 2, "value": "from sheet"}],
            )
            csv_storage._atomic_write(
                pd.DataFrame([{"id": "3", "value": "updated"}])
            )

            self.assertEqual(client.opened_title, "touchline")
            self.assertEqual(loaded.to_dict("records"), [{"id": "2", "value": "from sheet"}])
            self.assertEqual(
                worksheet.values,
                [["id", "value"], ["3", "updated"]],
            )
            self.assertEqual((worksheet.row_count, worksheet.col_count), (2, 2))
            self.assertEqual(
                pd.read_csv(path).to_dict("records"),
                [{"id": 3, "value": "updated"}],
            )

    def test_csv_and_sheet_edits_sync_in_both_directions_on_access(self) -> None:
        worksheet = FakeWorksheet([["id", "value"], ["1", "initial"]])
        spreadsheet = FakeSpreadsheet({"events": worksheet})
        env_patch, cache_patch, auth_patch, client = self._google_client_patches(
            spreadsheet
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            env_patch,
            cache_patch,
            auth_patch,
        ):
            path = Path(directory) / "events.csv"
            pd.DataFrame([{"id": "1", "value": "initial"}]).to_csv(
                path, index=False
            )
            csv_storage = storage.CsvStorage(path)
            csv_storage._read_csv(["id", "value"])

            pd.DataFrame([{"id": "2", "value": "from csv"}]).to_csv(
                path, index=False
            )
            from_csv = csv_storage._read_csv(["id", "value"])
            self.assertEqual(from_csv.loc[0, "value"], "from csv")
            self.assertEqual(worksheet.values[1], [2, "from csv"])

            worksheet.values = [["id", "value"], ["3", "from sheet"]]
            from_sheet = csv_storage._read_csv(["id", "value"])

            self.assertEqual(client.opened_title, "touchline")
            self.assertEqual(from_sheet.loc[0, "value"], "from sheet")
            self.assertEqual(
                pd.read_csv(path).loc[0, "value"],
                "from sheet",
            )

            path.write_text("id,value\n", encoding="utf-8")
            empty_from_csv = csv_storage._read_csv(["id", "value"])
            self.assertTrue(empty_from_csv.empty)
            self.assertEqual(worksheet.values, [["id", "value"]])

    def test_latest_modification_wins_when_both_sides_changed(self) -> None:
        worksheet = FakeWorksheet([["id", "value"], ["1", "initial"]])
        spreadsheet = FakeSpreadsheet({"events": worksheet})
        env_patch, cache_patch, auth_patch, client = self._google_client_patches(
            spreadsheet
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            env_patch,
            cache_patch,
            auth_patch,
        ):
            path = Path(directory) / "events.csv"
            pd.DataFrame([{"id": "1", "value": "initial"}]).to_csv(
                path, index=False
            )
            csv_storage = storage.CsvStorage(path)
            csv_storage._read_csv(["id", "value"])

            pd.DataFrame([{"id": "2", "value": "csv edit"}]).to_csv(
                path, index=False
            )
            worksheet.values = [["id", "value"], ["3", "sheet edit"]]
            spreadsheet.modified_time = datetime.now(timezone.utc) + timedelta(
                days=1
            )

            result = csv_storage._read_csv(["id", "value"])

            self.assertEqual(client.opened_title, "touchline")
            self.assertEqual(result.loc[0, "value"], "sheet edit")
            self.assertEqual(pd.read_csv(path).loc[0, "value"], "sheet edit")
            pd.DataFrame([{"id": "4", "value": "newest csv edit"}]).to_csv(
                path, index=False
            )
            worksheet.values = [["id", "value"], ["5", "older sheet edit"]]
            spreadsheet.modified_time = datetime.now(timezone.utc) - timedelta(
                days=1
            )

            latest = csv_storage._read_csv(["id", "value"])

            self.assertEqual(latest.loc[0, "value"], "newest csv edit")
            self.assertEqual(worksheet.values[1], [4, "newest csv edit"])

    def test_missing_credentials_keep_csv_storage_local(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.csv"
            path.write_text("id,value\n1,local\n", encoding="utf-8")
            with (
                patch.dict(os.environ, {"GOOGLE_SERVICE_ACCOUNT_JSON": ""}),
                patch.object(storage, "_GOOGLE_SPREADSHEET", None),
            ):
                frame = storage.CsvStorage(path)._read_csv(["id", "value"])

            self.assertEqual(frame.to_dict("records"), [{"id": 1, "value": "local"}])

    def test_repeated_sheet_reads_are_cached_until_a_write(self) -> None:
        worksheet = FakeWorksheet([["id", "value"], ["1", "remote"]])
        spreadsheet = FakeSpreadsheet({"events": worksheet})
        env_patch, cache_patch, auth_patch, client = self._google_client_patches(
            spreadsheet
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            env_patch,
            cache_patch,
            auth_patch,
        ):
            path = Path(directory) / "events.csv"
            csv_storage = storage.CsvStorage(path)
            csv_storage._read_csv(["id", "value"])
            csv_storage._read_csv(["id", "value"])

            self.assertEqual(client.opened_title, "touchline")
            self.assertEqual(worksheet.read_count, 1)

            csv_storage._atomic_write(
                pd.DataFrame([{"id": 2, "value": "updated"}])
            )
            csv_storage._read_csv(["id", "value"])

            self.assertEqual(worksheet.read_count, 2)

    def test_external_sheet_edits_are_visible_after_cache_expiry(self) -> None:
        worksheet = FakeWorksheet([["id", "value"], ["1", "before"]])
        spreadsheet = FakeSpreadsheet({"events": worksheet})
        env_patch, cache_patch, auth_patch, client = self._google_client_patches(
            spreadsheet
        )
        with (
            env_patch,
            cache_patch,
            auth_patch,
            patch.object(storage.time, "monotonic", side_effect=[0, 0, 1, 11, 11]),
        ):
            self.assertIs(storage._google_spreadsheet(), spreadsheet)
            self.assertEqual(client.opened_title, "touchline")
            values_before = storage._google_sheet_values(worksheet)
            worksheet.values = [["id", "value"], ["2", "after"]]
            cached_values = storage._google_sheet_values(worksheet)
            refreshed_values = storage._google_sheet_values(worksheet)

            self.assertEqual(values_before[1], ["1", "before"])
            self.assertEqual(cached_values[1], ["1", "before"])
            self.assertEqual(refreshed_values[1], ["2", "after"])
            self.assertEqual(worksheet.read_count, 2)

    def test_forced_reads_bypass_cache_before_read_modify_write(self) -> None:
        worksheet = FakeWorksheet([["id", "value"], ["1", "before"]])
        spreadsheet = FakeSpreadsheet({"events": worksheet})
        env_patch, cache_patch, auth_patch, client = self._google_client_patches(
            spreadsheet
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            env_patch,
            cache_patch,
            auth_patch,
        ):
            csv_storage = storage.CsvStorage(Path(directory) / "events.csv")
            csv_storage._read_csv(["id", "value"])
            worksheet.values = [["id", "value"], ["2", "after"]]

            refreshed = csv_storage._read_csv(
                ["id", "value"],
                force_remote_refresh=True,
            )

            self.assertEqual(client.opened_title, "touchline")
            self.assertEqual(refreshed.loc[0, "value"], "after")
            self.assertEqual(worksheet.read_count, 2)

    def test_prediction_updates_are_written_to_and_loaded_from_predictions_tab(self) -> None:
        columns = PredictionStorage.COLUMNS
        worksheet = FakeWorksheet(
            [
                columns,
                [
                    "match-1",
                    "2026-12-10",
                    "Home",
                    "Away",
                    "model-1",
                    "Old prediction",
                    "1",
                    "stored",
                    "2026-12-09T12:00:00+00:00",
                ],
            ],
            title="predictions",
        )
        spreadsheet = FakeSpreadsheet({"predictions": worksheet})
        env_patch, cache_patch, auth_patch, _client = self._google_client_patches(
            spreadsheet
        )

        with (
            tempfile.TemporaryDirectory() as directory,
            env_patch,
            cache_patch,
            auth_patch,
        ):
            prediction_storage = PredictionStorage(
                Path(directory) / "predictions.csv"
            )
            self.assertEqual(
                prediction_storage.load_predictions().iloc[0]["prediction"],
                "Old prediction",
            )

            prediction_storage.save_prediction(
                {
                    "match_id": "match-1",
                    "match_date": "2026-12-10",
                    "home_team": "Home",
                    "away_team": "Away",
                    "model": "model-1",
                    "prediction": "Updated prediction",
                    "prompt_version": "1",
                }
            )

            loaded = prediction_storage.load_predictions()
            self.assertEqual(
                worksheet.values[1][columns.index("prediction")],
                "Updated prediction",
            )
            self.assertEqual(loaded.iloc[0]["prediction"], "Updated prediction")


if __name__ == "__main__":
    unittest.main()
