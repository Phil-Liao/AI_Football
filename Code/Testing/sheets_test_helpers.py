from __future__ import annotations

import unittest
from unittest.mock import patch

import storage


class FakeWorksheet:
    def __init__(self, title: str, worksheet_id: int, spreadsheet_id: str) -> None:
        self.title = title
        self.id = worksheet_id
        self.spreadsheet_id = spreadsheet_id
        self.row_count = 1000
        self.col_count = 26
        self.values: list[list[object]] = []
        self.read_count = 0

    def get_all_values(self) -> list[list[str]]:
        self.read_count += 1
        return [[str(value) for value in row] for row in self.values]


class FakeSpreadsheet:
    def __init__(self) -> None:
        self.id = str(id(self))
        self._worksheets: dict[str, FakeWorksheet] = {}
        self.batch_update_calls: list[dict[str, object]] = []
        self.batch_update_error: Exception | None = None

    def worksheets(self) -> list[FakeWorksheet]:
        return list(self._worksheets.values())

    def add_worksheet(self, title: str, *, rows: int, cols: int) -> FakeWorksheet:
        if rows < 1 or cols < 1:
            raise AssertionError("Worksheet dimensions must be positive")
        worksheet = FakeWorksheet(title, len(self._worksheets) + 1, self.id)
        worksheet.row_count = rows
        worksheet.col_count = cols
        self._worksheets[title] = worksheet
        return worksheet

    def batch_update(self, body: dict[str, object]) -> None:
        if self.batch_update_error is not None:
            raise self.batch_update_error
        self.batch_update_calls.append(body)
        for request in body["requests"]:
            if "updateSheetProperties" in request:
                properties = request["updateSheetProperties"]["properties"]
                worksheet = self._worksheet_by_id(properties["sheetId"])
                worksheet.row_count = properties["gridProperties"]["rowCount"]
                worksheet.col_count = properties["gridProperties"]["columnCount"]
            elif "updateCells" in request:
                update = request["updateCells"]
                worksheet = self._worksheet_by_id(update["range"]["sheetId"])
                if "rows" not in update:
                    worksheet.values = []
                else:
                    worksheet.values = [
                        [self._entered_value(cell.get("userEnteredValue")) for cell in row["values"]]
                        for row in update["rows"]
                    ]

    def _worksheet_by_id(self, worksheet_id: int) -> FakeWorksheet:
        return next(
            worksheet
            for worksheet in self._worksheets.values()
            if worksheet.id == worksheet_id
        )

    @staticmethod
    def _entered_value(value: dict[str, object] | None) -> object:
        if value is None:
            return ""
        return next(iter(value.values()))


def attach_fake_google_sheets(test_case: unittest.TestCase) -> FakeSpreadsheet:
    spreadsheet = FakeSpreadsheet()
    patchers = [
        patch.object(storage, "_google_spreadsheet", return_value=spreadsheet),
        patch.dict(storage._GOOGLE_WORKSHEETS, {}, clear=True),
        patch.dict(storage._SHEET_VALUES_CACHE, {}, clear=True),
        patch.dict(storage._PENDING_GOOGLE_SHEET_WRITES, {}, clear=True),
        patch.object(storage, "_GOOGLE_SHEET_FLUSH_TIMER", None),
        patch.object(storage, "_schedule_google_sheet_flush_locked"),
    ]
    for patcher in patchers:
        patcher.start()
        test_case.addCleanup(patcher.stop)
    return spreadsheet