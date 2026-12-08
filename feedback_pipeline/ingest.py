"""Adapters return records and original headers without changing answer meaning."""

import csv
from pathlib import Path
import sqlite3


def validate_headers(headers):
    if not headers or any(not isinstance(h, str) or not h.strip() for h in headers):
        raise ValueError("Every input column needs a non-empty text header")
    if len(set(headers)) != len(headers):
        raise ValueError("Duplicate input column headers are not allowed")


def read_input(path, *, sheet=None, table=None):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv"}:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle, delimiter="\t" if suffix == ".tsv" else ",", strict=True)
            headers = reader.fieldnames or []
            validate_headers(headers)
            rows = []
            for line, row in enumerate(reader, 2):
                if None in row or any(v is None for v in row.values()):
                    raise ValueError(f"Row {line}: column count does not match the header")
                rows.append(row)
        return headers, rows
    if suffix == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise ValueError('Excel import requires: pip install -e ".[excel]"') from exc
        workbook = load_workbook(path, read_only=True, data_only=False)
        try:
            if sheet is None and len(workbook.sheetnames) != 1:
                raise ValueError("Workbook has multiple sheets; select one with --sheet")
            selected = sheet or workbook.sheetnames[0]
            if selected not in workbook.sheetnames:
                raise ValueError(f"Unknown worksheet {selected!r}")
            iterator = workbook[selected].iter_rows()
            first = next(iterator, ())
            # Ignore formatting-only trailing columns.
            header_values = [cell.value for cell in first]
            while header_values and header_values[-1] is None:
                header_values.pop()
            headers = header_values
            validate_headers(headers)
            rows = []
            for line, cells in enumerate(iterator, 2):
                if any(cell.data_type == "f" for cell in cells):
                    raise ValueError(f"Row {line}: formula inputs are not supported; export values")
                values = [cell.value for cell in cells]
                if not any(v is not None for v in values):
                    continue
                if any(v is not None for v in values[len(headers):]):
                    raise ValueError(f"Row {line}: values exist in columns without headers")
                values = values[:len(headers)]
                values += [None] * (len(headers) - len(values))
                rows.append(dict(zip(headers, values)))
            return headers, rows
        finally:
            workbook.close()
    if suffix in {".db", ".sqlite", ".sqlite3"}:
        if not table:
            raise ValueError("SQLite input requires --table")
        # Read-only mode also prevents accidentally creating a missing database.
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?", (table,)
            ).fetchone()
            if not exists:
                raise ValueError(f"Unknown SQLite table or view {table!r}")
            quoted = '"' + table.replace('"', '""') + '"'
            cursor = connection.execute(f"SELECT * FROM {quoted}")
            headers = [description[0] for description in cursor.description]
            validate_headers(headers)
            return headers, [dict(zip(headers, row)) for row in cursor]
        finally:
            connection.close()
    raise ValueError("Supported inputs: .csv, .tsv, .xlsx, .db, .sqlite, .sqlite3")
