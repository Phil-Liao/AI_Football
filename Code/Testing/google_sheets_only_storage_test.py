import os
import unittest
from unittest.mock import patch

import pandas as pd

import storage
from sheets_test_helpers import attach_fake_google_sheets


class GoogleSheetsCredentialTests(unittest.TestCase):
    def test_missing_credentials_fail_instead_of_using_local_storage(self) -> None:
        with (
            patch.dict(os.environ, {"GOOGLE_SERVICE_ACCOUNT_JSON": ""}),
            patch.object(storage, "_GOOGLE_SPREADSHEET", None),
        ):
            with self.assertRaisesRegex(RuntimeError, "requires GOOGLE_SERVICE_ACCOUNT_JSON"):
                storage._google_spreadsheet()


class GoogleSheetsOnlyStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spreadsheet = attach_fake_google_sheets(self)

    def test_empty_worksheet_loads_as_an_empty_frame(self) -> None:
        frame = storage.GoogleSheetsStorage("events")._read_frame(["id", "value"])

        self.assertTrue(frame.empty)
        self.assertEqual(list(frame.columns), ["id", "value"])
        self.assertIn("events", self.spreadsheet._worksheets)

    def test_buffered_writes_coalesce_and_update_worksheets(self) -> None:
        event_storage = storage.GoogleSheetsStorage("events")
        score_storage = storage.GoogleSheetsStorage("scores")
        event_storage._write_frame(pd.DataFrame([{"id": 1, "value": "first"}]))
        latest = pd.DataFrame([{"id": 2, "value": "latest"}])
        event_storage._write_frame(latest)
        score_storage._write_frame(pd.DataFrame([{"id": 3, "value": "score"}]))

        self.assertEqual(self.spreadsheet.batch_update_calls, [])
        storage._flush_pending_google_sheet_writes()

        self.assertEqual(len(self.spreadsheet.batch_update_calls), 1)
        self.assertEqual(
            self.spreadsheet._worksheets["events"].values,
            [["id", "value"], [2, "latest"]],
        )
        self.assertEqual(
            self.spreadsheet._worksheets["scores"].values,
            [["id", "value"], [3, "score"]],
        )

    def test_failed_batch_remains_queued_for_retry(self) -> None:
        sheet_storage = storage.GoogleSheetsStorage("events")
        sheet_storage._write_frame(pd.DataFrame([{"id": 1, "value": "saved"}]))
        self.spreadsheet.batch_update_error = RuntimeError("temporary API failure")

        with self.assertRaisesRegex(RuntimeError, "temporary API failure"):
            storage._flush_pending_google_sheet_writes()
        self.assertEqual(len(storage._PENDING_GOOGLE_SHEET_WRITES), 1)

        self.spreadsheet.batch_update_error = None
        storage._flush_pending_google_sheet_writes()

        self.assertEqual(
            self.spreadsheet._worksheets["events"].values,
            [["id", "value"], [1, "saved"]],
        )
        self.assertEqual(storage._PENDING_GOOGLE_SHEET_WRITES, {})

    def test_reads_and_writes_use_the_worksheet_as_the_source_of_truth(self) -> None:
        worksheet = self.spreadsheet.add_worksheet("events", rows=1000, cols=26)
        worksheet.values = [["id", "value"], ["2", "from sheet"]]
        sheet_storage = storage.GoogleSheetsStorage("events")

        loaded = sheet_storage._read_frame(["id", "value"])
        sheet_storage._write_frame(pd.DataFrame([{"id": 3, "value": "updated"}]))
        storage._flush_pending_google_sheet_writes()

        self.assertEqual(loaded.to_dict("records"), [{"id": "2", "value": "from sheet"}])
        self.assertEqual(worksheet.values, [["id", "value"], [3, "updated"]])

    def test_sheet_reads_are_cached_and_forced_refresh_bypasses_cache(self) -> None:
        worksheet = self.spreadsheet.add_worksheet("events", rows=1000, cols=26)
        worksheet.values = [["id", "value"], ["1", "before"]]
        sheet_storage = storage.GoogleSheetsStorage("events")

        before = sheet_storage._read_frame(["id", "value"])
        worksheet.values = [["id", "value"], ["2", "after"]]
        cached = sheet_storage._read_frame(["id", "value"])
        refreshed = sheet_storage._read_frame(
            ["id", "value"], force_remote_refresh=True
        )

        self.assertEqual(before.loc[0, "value"], "before")
        self.assertEqual(cached.loc[0, "value"], "before")
        self.assertEqual(refreshed.loc[0, "value"], "after")
        self.assertEqual(worksheet.read_count, 2)

    def test_worksheet_missing_expected_columns_is_rejected(self) -> None:
        worksheet = self.spreadsheet.add_worksheet("events", rows=1000, cols=26)
        worksheet.values = [["id", "other"], ["1", "value"]]

        with self.assertRaisesRegex(ValueError, "missing expected column"):
            storage.GoogleSheetsStorage("events")._read_frame(["id", "value"])

    def test_nonempty_worksheet_without_headers_is_rejected(self) -> None:
        worksheet = self.spreadsheet.add_worksheet("events", rows=1000, cols=26)
        worksheet.values = [["", ""], ["1", "value"]]

        with self.assertRaisesRegex(ValueError, "has no header row"):
            storage.GoogleSheetsStorage("events")._read_frame(["id", "value"])


if __name__ == "__main__":
    unittest.main()