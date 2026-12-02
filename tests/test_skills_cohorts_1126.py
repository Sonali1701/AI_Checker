"""Cohorts on the PW Skills page (26 Nov 2026): a sheet maps each cohort to its batches,
choosing a cohort ticks all of them, and one run checks every batch still ticked."""
import asyncio
import base64
import io
import json
import os
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import skills_cohorts  # noqa: E402
import skills_report  # noqa: E402
import skills_workflow as sw  # noqa: E402
from test_skills_workflow import FakePortal, SignedIn, graded, make, new_run, row, run_to_end  # noqa: E402

SHEET = """Cohort,Batch Name
DA,Data Analytics with  AI Course - Pre | ON_MSF_5Apr2026
DA,Data Analytics with  AI Course | Pro_ON_MSF_Sept26
DA,Data Analytics with  AI Course | Pro_ON_MSF_Sept26
,
DS,Data Science with Generative AI | DSFEB-26
FSD,Full Stack Development with AI | FSDPWC_Feb_26
"""


def test_the_sheet_gives_each_cohort_its_batches_in_order():
    cohorts = skills_cohorts.parse(SHEET.encode(), "sheet.csv")
    assert [c["name"] for c in cohorts] == ["DA", "DS", "FSD"]
    assert cohorts[0]["batches"] == ["Data Analytics with AI Course - Pre | ON_MSF_5Apr2026",
                                     "Data Analytics with AI Course | Pro_ON_MSF_Sept26"]


def test_an_excel_sheet_and_other_headings_are_read():
    from openpyxl import Workbook
    book = Workbook()
    book.active.append(["Sr", "Batch", "Programme"])
    book.active.append([1, "Full Stack Development with AI | FSD_Feb_26", "FSD"])
    out = io.BytesIO()
    book.save(out)
    assert skills_cohorts.parse(out.getvalue(), "c.xlsx") == [{"name": "FSD", "batches": ["Full Stack Development with AI | FSD_Feb_26"]}]


def test_a_sheet_without_headings_uses_the_first_two_columns():
    cohorts = skills_cohorts.parse(b"DA,Data Analytics | X1\nDA,Data Analytics | X2\n", "s.csv")
    assert cohorts == [{"name": "DA", "batches": ["Data Analytics | X1", "Data Analytics | X2"]}]


def test_an_empty_sheet_says_what_it_needs():
    with pytest.raises(skills_cohorts.CohortSheetError, match="empty"):
        skills_cohorts.parse(b"\n\n", "s.csv")


def test_a_private_link_says_how_to_share_it(monkeypatch):
    import integrated_workflow

    def refuse(url):
        raise integrated_workflow.GoogleSheetError("Sheet requires sign-in", 403)
    monkeypatch.setattr(integrated_workflow, "download_google_sheet", refuse)
    with pytest.raises(skills_cohorts.CohortSheetError, match="Anyone with the link can view"):
        skills_cohorts.read_link("https://docs.google.com/spreadsheets/d/abc/edit")


def test_a_private_sheet_is_read_with_the_persons_google_account(monkeypatch):
    import integrated_workflow
    seen = {}

    def connected(url, token):
        seen["token"] = token
        return json.dumps({"format": integrated_workflow.GOOGLE_SNAPSHOT_FORMAT, "tabs": [
            {"name": "Other", "gid": "5", "rows": [["Cohort", "Batch Name"], ["XX", "Wrong tab | Z"]]},
            {"name": "Sheet1", "gid": "0", "rows": [["Cohort", "Batch Name"], ["DA", "Data Analytics | DAFEB_26"], ["DA"]]},
        ]}).encode()
    monkeypatch.setattr(integrated_workflow, "download_connected_google_sheet", connected)
    cohorts = skills_cohorts.read_connected("https://docs.google.com/spreadsheets/d/abc/edit?gid=0#gid=0", "TOKEN")
    assert cohorts == [{"name": "DA", "batches": ["Data Analytics | DAFEB_26"]}] and seen["token"] == "TOKEN"


class Batches:
    def __init__(self, courses):
        self.all = courses

    def courses(self, name="", limit=50, skip=0):
        hits = [c for c in self.all if name.casefold() in f"{c['title']} {c['batch']}".casefold()]
        return hits[skip:skip + limit]


def test_each_batch_name_is_found_on_the_portal():
    portal_ = Batches([
        {"id": "A1", "title": "Data Analytics with  AI Course - Pre", "batch": "ON_MSF_5Apr2026"},
        {"id": "A2", "title": "Data Analytics with AI Course - Pro", "batch": "ON_MSF_5Apr2026"},
        {"id": "B1", "title": "Data Analytics with  AI Course", "batch": "Pro_ON_MSF_Sept26"},
        {"id": "C1", "title": "Data Science with Generative AI ", "batch": "DSFEB-26"},
        {"id": "D1", "title": "Full Stack Development with AI", "batch": "FSDPWC_Feb_26"},
        {"id": "D2", "title": "Full Stack Development with AI", "batch": "FSDPWC_Feb_26"},
    ])
    names = ["Data Analytics with AI Course - Pre | ON_MSF_5Apr2026", "Data Analytics with  AI Course | Pro_ON_MSF_Sept26",
             "Data Science with Generative AI | DSFEB-26", "Full Stack Development with AI | FSDPWC_Feb_26",
             "Data Analytics with AI Course | NOT_A_BATCH"]
    result = {r["name"]: r for r in skills_cohorts.resolve(portal_, names)}
    assert result[names[0]]["status"] == "found" and result[names[0]]["matches"][0]["id"] == "A1"   # Pre, not Pro
    assert result[names[1]]["status"] == "found" and result[names[1]]["matches"][0]["id"] == "B1"
    assert result[names[2]]["status"] == "found"
    assert result[names[3]]["status"] == "several" and {m["id"] for m in result[names[3]]["matches"]} == {"D1", "D2"}
    assert result[names[4]]["status"] == "not_found" and result[names[4]]["matches"] == []
    assert [r["name"] for r in skills_cohorts.resolve(portal_, names)] == names


def test_one_run_checks_every_ticked_batch_and_posts_each_to_its_own(tmp_path):
    http = FakePortal([row("S1", course="C1"), row("S2", course="C2", email="b@x.com"), row("S3", course="C9", email="c@x.com")])
    store = make(tmp_path, http)
    run = store.create("owner", {"id": "C1", "title": "Cohort DA: 2 batches"},
                       {"titles": [], "learners": [], "most_copies": 0, "copies_at_once": 2, "auto_post": True},
                       courses=[{"id": "C1", "title": "DA | ONE"}, {"id": "C2", "title": "DA | TWO"}], cohort="DA")
    run = run_to_end(store, run)
    assert sorted((c["id"], c["batch"]) for c in run["copies"]) == [("S1", "DA | ONE"), ("S2", "DA | TWO")]
    assert sorted(path for path, _body in http.grades) == ["S1/C1/L1", "S2/C2/L1"]
    assert "collecting" not in run
    report = skills_report.build(run, store.folder(run["id"]))
    assert report["cohort"] == "DA" and report["batches_in_run"] == 2
    assert {item["batch"]: item["posted"] for item in report["batches"]} == {"DA | ONE": 1, "DA | TWO": 1}


def test_a_copy_another_cohort_run_has_is_not_checked_twice(tmp_path):
    http, grade = FakePortal([row("S1", course="C1")]), graded()
    store = make(tmp_path, http, grade)
    options = {"titles": [], "learners": [], "most_copies": 0, "copies_at_once": 2, "auto_post": False}
    run_to_end(store, store.create("owner", {"id": "C1", "title": "x"}, options,
                                    courses=[{"id": "C1", "title": "A"}, {"id": "C2", "title": "B"}], cohort="DA"))
    second = run_to_end(store, new_run(store))          # the single-batch run of C1
    assert second["copies"] == [] and second["skipped_elsewhere"] == 1 and len(grade.calls) == 1


def routes(tmp_path):
    token = "h." + base64.urlsafe_b64encode(json.dumps({"sub": "me"}).encode()).decode().rstrip("=") + ".s"
    from fastapi import FastAPI
    app = FastAPI()
    store = sw.install(app, lambda authorization: token, graded(), tmp_path / "s")
    store.start = lambda run_id, authorization: None
    return store, {(route.path, tuple(sorted(route.methods))): route.endpoint for route in app.routes if hasattr(route, "methods")}


class Request:
    def __init__(self, body):
        self.client, self.headers, self._body = SimpleNamespace(host="127.0.0.1"), {"content-type": "application/json"}, body

    async def json(self):
        return self._body


def test_the_page_can_start_a_cohort_run(tmp_path, monkeypatch):
    store, endpoints = routes(tmp_path)
    monkeypatch.setattr(store.sign_in, "client", lambda: object(), raising=False)
    create = endpoints[("/api/skills/runs", ("POST",))]
    page = asyncio.run(create(Request({"courses": [{"id": "C1", "title": "DA | ONE"}, {"id": "C2", "title": "DA | TWO"},
                                                   {"id": "C1", "title": "DA | ONE"}], "cohort": "DA",
                                       "learners": "", "most_copies": 0, "copies_at_once": 3}), "Bearer app"))
    assert page["courses"] == [{"id": "C1", "title": "DA | ONE"}, {"id": "C2", "title": "DA | TWO"}]
    assert page["cohort"] == "DA" and page["course"]["title"] == "Cohort DA: 2 batches"
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        asyncio.run(create(Request({"courses": [{"id": "../x", "title": "bad"}], "cohort": "DA"}), "Bearer app"))


def test_the_page_reads_a_sheet_link(tmp_path, monkeypatch):
    store, endpoints = routes(tmp_path)
    monkeypatch.setattr(skills_cohorts, "read_link", lambda url: skills_cohorts.parse(SHEET.encode()))
    load = endpoints[("/api/skills/cohort-sheet", ("POST",))]
    page = asyncio.run(load(Request({"url": "https://docs.google.com/spreadsheets/d/abc/edit"}), "Bearer app"))
    assert [c["name"] for c in page["cohorts"]] == ["DA", "DS", "FSD"]
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        asyncio.run(load(Request({"url": "https://example.com/sheet"}), "Bearer app"))


def test_a_sheet_needing_sign_in_asks_the_page_to_connect_google(tmp_path, monkeypatch):
    from fastapi import HTTPException
    store, endpoints = routes(tmp_path)

    def private(url):
        raise skills_cohorts.NeedsGoogle("The sheet is not shared by link.")
    monkeypatch.setattr(skills_cohorts, "read_link", private)
    monkeypatch.setattr(skills_cohorts, "read_connected", lambda url, token: [{"name": "DA", "batches": [token]}])
    load = endpoints[("/api/skills/cohort-sheet", ("POST",))]
    url = "https://docs.google.com/spreadsheets/d/abc/edit"
    with pytest.raises(HTTPException) as err:
        asyncio.run(load(Request({"url": url}), "Bearer app"))
    assert err.value.status_code == 409
    signed = Request({"url": url})
    signed.headers = {**signed.headers, "x-google-sheets-token": "GOOGLE"}
    assert asyncio.run(load(signed, "Bearer app"))["cohorts"][0]["batches"] == ["GOOGLE"]
