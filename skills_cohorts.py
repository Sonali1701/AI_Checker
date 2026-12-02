"""Cohorts for the PW Skills page: a sheet that maps each cohort to its batches (26 Nov 2026).

The user's sheet has a "Cohort" column (DA, DS, FSD) and a "Batch Name" column written the
way the page shows a batch, "Course name | Batch code". Choosing a cohort ticks all its
batches; each is found on the admin portal by that name (skills_workflow.find_batches, exact
match), and one run then checks every batch still ticked.
"""
from __future__ import annotations

import concurrent.futures
import csv
import io
import re

MOST_ROWS = 2000
MOST_BATCHES_PER_RUN = 150
_COHORT_HEADER = re.compile(r"cohort|programme|program|course group", re.IGNORECASE)
_BATCH_HEADER = re.compile(r"batch", re.IGNORECASE)


class CohortSheetError(ValueError):
    """A sheet the page cannot use, with what to do about it."""


class NeedsGoogle(CohortSheetError):
    """The sheet is not shared by link: the page offers to read it with the person's Google account."""


def _rows(data: bytes, filename: str) -> list[list[str]]:
    name = str(filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")) or data[:2] == b"PK":
        import openpyxl
        try:
            book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001 - shown on the page
            raise CohortSheetError(f"The Excel file could not be read ({type(exc).__name__}).") from None
        try:
            sheet = book.worksheets[0]
            return [["" if value is None else str(value) for value in row]
                    for row in sheet.iter_rows(values_only=True, max_row=MOST_ROWS + 1)]
        finally:
            book.close()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CohortSheetError("The file is not a CSV or Excel sheet.") from None
    return [row for row in csv.reader(io.StringIO(text))][: MOST_ROWS + 1]


def parse(data: bytes, filename: str = "sheet.csv") -> list[dict]:
    """[{"name": cohort, "batches": [batch names in sheet order]}] in sheet order. The cohort and
    batch columns are found by their headings ("Cohort", "Batch Name"), else the first two."""
    return parse_rows(_rows(data, filename))


def parse_rows(rows) -> list[dict]:
    rows = [[" ".join(str("" if cell is None else cell).split()) for cell in row] for row in rows][: MOST_ROWS + 1]
    rows = [row for row in rows if any(row)]
    if not rows:
        raise CohortSheetError("The sheet is empty.")
    head = rows[0]
    cohort_col = next((i for i, cell in enumerate(head) if _COHORT_HEADER.search(cell)), None)
    batch_col = next((i for i, cell in enumerate(head) if _BATCH_HEADER.search(cell) and i != cohort_col), None)
    if cohort_col is None or batch_col is None:
        if len(head) < 2:
            raise CohortSheetError("The sheet needs two columns: Cohort and Batch Name.")
        cohort_col, batch_col = 0, 1
        body = rows if not any(_COHORT_HEADER.search(c) or _BATCH_HEADER.search(c) for c in head) else rows[1:]
    else:
        body = rows[1:]
    cohorts: dict[str, list[str]] = {}
    for row in body:
        cohort = row[cohort_col] if cohort_col < len(row) else ""
        batch = row[batch_col] if batch_col < len(row) else ""
        if not cohort or not batch:
            continue
        batches = cohorts.setdefault(cohort, [])
        if batch not in batches:
            batches.append(batch)
    if not cohorts:
        raise CohortSheetError("No rows with both a cohort and a batch name were found.")
    return [{"name": name, "batches": batches} for name, batches in cohorts.items()]


def read_link(url: str) -> list[dict]:
    """The cohorts in a Google Sheet shared as "anyone with the link can view"."""
    import integrated_workflow
    try:
        data = integrated_workflow.download_google_sheet(url)
    except integrated_workflow.GoogleSheetError:
        raise NeedsGoogle("The sheet is not shared by link. Connect Google to read it with your account, or "
                          "share it as \"Anyone with the link can view\", or upload it as Excel or CSV.") from None
    except ValueError as exc:
        raise CohortSheetError(str(exc)) from None
    return parse(data, "sheet.csv")


def read_connected(url: str, access_token: str) -> list[dict]:
    """The cohorts in a Google Sheet read with the person's own Google account (the copy
    workflow's Sheets connection, integrated_workflow.download_connected_google_sheet): the
    token goes to the Google Sheets API only and is not kept. The tab in the link is read."""
    import integrated_workflow
    try:
        data = integrated_workflow.download_connected_google_sheet(url, access_token)
        tabs = integrated_workflow.google_snapshot(data, "sheet.google-sheet.json")
        _document, gid = integrated_workflow.google_sheet_location(url)
    except ValueError as exc:       # GoogleSheetError is a ValueError: its message says what to do
        raise CohortSheetError(str(exc)) from None
    tab = next((tab for tab in tabs if str(tab.get("gid")) == str(gid)), tabs[0])
    return parse_rows(tab["rows"])


def resolve(client, names: list[str], workers: int = 4) -> list[dict]:
    """Each batch name found on the admin portal, in the order given:
    {"name", "status": "found" | "several" | "not_found" | "error", "matches": [{id, title, batch}],
     "detail"}."""
    from skills_workflow import _plain, batch_match, find_batches

    def one(name: str) -> dict:
        try:
            found = find_batches(client, name)["courses"]
        except Exception as exc:  # noqa: BLE001 - one batch never stops the others
            return {"name": name, "status": "error", "matches": [], "detail": " ".join(str(exc).split())[:200]}
        exact = [c for c in found if batch_match(c, name) == "exact"]
        if not exact and "|" in name:
            # The same batch code under a course name written a little differently.
            code = _plain(name.rsplit("|", 1)[1])
            exact = [c for c in found if code and _plain(c.get("batch")) == code]
        matches = [{"id": c["id"], "title": c.get("title", ""), "batch": c.get("batch", "")} for c in exact]
        status = "found" if len(matches) == 1 else "several" if matches else "not_found"
        return {"name": name, "status": status, "matches": matches, "detail": ""}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="skills-cohort") as pool:
        return list(pool.map(one, names))
