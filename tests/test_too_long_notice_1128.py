# -*- coding: utf-8 -*-
"""A copy skipped for length must tell the student, not vanish.

28 Nov 2026: 46 copies from 37 students were skipped for running past the page
limit, and every one of those 37 students ended the day with no result at all.
Three of the files were opened by hand and none held any answers: a 488-page
state board syllabus, 165 pages of coaching material, and merged CBSE sample
question papers. The page limit is right to refuse them, and raising it would
mean paying to OCR a syllabus. What was missing is that the student was never
told, so the copy sat pending on the portal and nobody knew to re-upload.

So the limit now posts an ordinary rejection: the student's own file goes back
with 0 marks and the whole message as the portal comment, in the operator's own
words (28 Nov 2026). No notice page is made for this case. The portal needs a
file with any rejection, and the student's own upload is that file, which is
already how a copy that is not a genuine answer sheet is handled.

This is the copy workflow only. The PW Skills tool does not use this module.
"""
from __future__ import annotations

import os
import re
import sys
import unicodedata

import fitz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import integrated_workflow as workflow
import unreadable_notice as notice
from test_workflow_copy_retries import WorkflowFixture

LONG_ENOUGH = workflow.MAX_COPY_PAGES + 50


def long_pdf(pages=LONG_ENOUGH):
    with fitz.open() as document:
        for n in range(pages):
            document.new_page().insert_text((30, 30), f"Syllabus page {n + 1}")
        return document.tobytes()


def page_text(data):
    with fitz.open(stream=data, filetype="pdf") as document:
        return re.sub(r"\s+", " ", unicodedata.normalize("NFKD", document[0].get_text()))


def test_both_wordings_are_classed_as_too_long_not_wrong_type():
    named = f"The file has 488 pages, more than the {workflow.MAX_COPY_PAGES} an answer sheet could run to."
    plain = "The file has 200 pages, more than an answer sheet could run to."
    for message in (named, plain):
        assert notice.reason_code(message) == notice.TOO_LONG, message
        assert notice.worth_a_notice(message), "another download cannot shorten the file"
        assert "not a PDF or a photo" not in notice.notice_comment(message)
    # Short enough for the portal's comment box, which the vendor code will not shorten itself.
    assert len(notice.COMMENTS[notice.TOO_LONG]) <= 480
    # Student-facing wording: plain sentences, no semicolons and no dashes.
    assert not set(";-") & set("".join(notice.REASONS[notice.TOO_LONG]))


def test_an_over_long_copy_is_rejected_with_the_message_as_the_comment(tmp_path):
    fixture = WorkflowFixture(tmp_path)
    run = fixture.create()            # question paper and key stay one page
    fixture.pdf = long_pdf()          # every downloaded copy is now far too long
    saved = fixture.work(run)

    for row in saved["rows"]:
        assert row["stage"] in ("rejected", "rejection_submitted"), row
        assert row["rejection_code"] == "FILE_TOO_LONG"
        # The operator's letter, in full, is what the portal receives.
        assert row["rejection_reason"] == notice.COMMENTS[notice.TOO_LONG]
        assert row["rejection_reason"].startswith("Dear Student,")
        assert row["rejection_reason"].rstrip().endswith("PW Team")
        assert "upload only the pages of your own answer sheet" in row["rejection_reason"]
        # No notice page is made, and no internal wording reaches the student: the
        # page count and the limit stay in the operator's note.
        assert not row.get("notice")
        assert not fixture.store.notice_path(saved, row["submission_id"]).exists()
        assert str(workflow.MAX_COPY_PAGES) not in row["rejection_reason"]
        assert str(workflow.MAX_COPY_PAGES) in row["note"]
        # Nothing was graded, so nothing was paid for.
        assert fixture.calls[("grade", row["submission_id"])] == 0


def test_the_operator_can_still_hold_rejections_back_from_the_portal(tmp_path):
    """submit_rejections False marks the copy but posts nothing, as for any rejection."""
    fixture = WorkflowFixture(tmp_path)
    run = fixture.create()
    run["options"]["submit_rejections"] = False
    fixture.store.save(run)
    fixture.pdf = long_pdf()
    saved = fixture.work(run)
    for row in saved["rows"]:
        assert row["stage"] == "rejected", row
        assert row["rejection_reason"] == notice.COMMENTS[notice.TOO_LONG]
        assert fixture.calls[("reject", row["submission_id"])] == 0
