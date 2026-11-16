"""The .eml ingestion path and the capability list that decides what the UI may offer.

Both exist because the hosted backend cannot transcode or run OCR: the multimodal source a judge
can actually use is the campaign's own marketing email export, and the modality picker must say
what the host can do instead of accepting a file it can only warn about.
"""

import uuid

import pytest

import app.services.extraction as ex

EML_MULTIPART = (
    b"From: Nexus Marketing <news@nexus.example>\r\n"
    b"To: beta-list@nexus.example\r\n"
    b"Subject: Q3 launch: best-in-class onboarding, free forever\r\n"
    b"Date: Tue, 11 Nov 2026 09:12:00 +0000\r\n"
    b"MIME-Version: 1.0\r\n"
    b'Content-Type: multipart/mixed; boundary="OUTER"\r\n'
    b"\r\n"
    b"--OUTER\r\n"
    b"Content-Type: multipart/alternative; boundary=\"INNER\"\r\n\r\n"
    b"--INNER\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
    b"Our onboarding is best-in-class.\r\nThe Nexus plan is free forever for every customer.\r\n"
    b"--INNER\r\n"
    b"Content-Type: text/html; charset=utf-8\r\n\r\n"
    b"<html><body><p>Our onboarding is <b>best-in-class</b>.</p>"
    b"<p>The Nexus plan is free forever for every customer.</p></body></html>\r\n"
    b"--INNER--\r\n"
    b"--OUTER\r\n"
    b"Content-Type: application/pdf; name=\"one-pager.pdf\"\r\n"
    b"Content-Disposition: attachment; filename=\"one-pager.pdf\"\r\n"
    b"Content-Transfer-Encoding: base64\r\n\r2V4YW1wbGU=\r\n"
    b"--OUTER\r\n"
    b'Content-Type: image/png; name="banner.png"\r\n'
    b"Content-Disposition: attachment; filename=\"banner.png\"\r\n"
    b"Content-Transfer-Encoding: base64\r\n\r\niVBORw0KGgo=\r\n"
    b"--OUTER--\r\n"
)

EML_HEADERS_ONLY = (
    b"From: sender@nexus.example\r\nTo: list@nexus.example\r\n"
    b"Subject: (no body)\r\nMIME-Version: 1.0\r\n"
    b"Content-Type: multipart/mixed; boundary=\"X\"\r\n\r\n"
    b"--X\r\nContent-Type: application/octet-stream; name=\"blob.bin\"\r\n"
    b"Content-Disposition: attachment; filename=\"blob.bin\"\r\n\r\ndata\r\n--X--\r\n"
)

EML_QUOTED_PRINTABLE = (
    b"Subject: =?utf-8?B?TGF1bmNoIHJlY2Fw?= \r\n"
    b"From: ops@nexus.example\r\nMIME-Version: 1.0\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n"
    b"Content-Transfer-Encoding: quoted-printable\r\n\r\n"
    b"We are the =3Dfastest setup in the region, guaranteed.\r\n"
)


def _email(data, filename="campaign.eml", mime="message/rfc822"):
    return ex.extract_content("EMAIL", str(uuid.uuid4()), None, file_data=data, mime=mime,
                              filename=filename)


def test_a_multipart_export_yields_headers_body_and_attachment_names():
    canonical = _email(EML_MULTIPART)

    assert canonical.input_type == "EMAIL"
    assert canonical.extraction_status == "COMPLETE"
    kinds = [b.kind for b in canonical.blocks]
    assert kinds[0] == "email_headers"
    assert "Subject: Q3 launch: best-in-class onboarding, free forever" in canonical.blocks[0].text
    assert "From: Nexus Marketing <news@nexus.example>" in canonical.blocks[0].text
    # The plain part wins over the HTML alternative, so markup never leaks into the analysis.
    assert "<b>" not in canonical.full_text
    assert "free forever for every customer" in canonical.full_text
    assert [b.text for b in canonical.blocks if b.kind == "attachment"] == [
        "Attached file: one-pager.pdf (application/pdf)",
        "Attached file: banner.png (image/png)",
    ]
    assert canonical.metadata["attachment_count"] == 2
    assert canonical.metadata["subject"].startswith("Q3 launch")


def test_the_attachment_warning_says_what_was_not_read():
    canonical = _email(EML_MULTIPART)

    assert any("recorded by name only" in w for w in canonical.warnings), canonical.warnings
    assert not any("no text or HTML body" in w for w in canonical.warnings)


def test_offsets_point_at_the_text_the_rest_of_the_product_sees():
    """A quoted finding has to map back to the header, paragraph or attachment line it came from."""
    canonical = _email(EML_MULTIPART)

    for block in canonical.blocks:
        assert canonical.full_text[block.location.char_start:block.location.char_end] == block.text
    body = [b for b in canonical.blocks if b.location.section == "body"]
    assert body, "the plain-text part produced no blocks"
    assert "best-in-class" in canonical.full_text[body[0].location.char_start:body[0].location.char_end]


def test_an_export_with_no_text_body_is_partial_and_says_so():
    canonical = _email(EML_HEADERS_ONLY)

    assert canonical.extraction_status == "PARTIAL"
    assert any("no text or HTML body part" in w for w in canonical.warnings), canonical.warnings
    assert "Subject: (no body)" in canonical.full_text
    assert "Attached file: blob.bin" in canonical.full_text


def test_encoded_headers_and_quoted_printable_are_decoded_not_dumped():
    canonical = _email(EML_QUOTED_PRINTABLE, filename="launch-pr.eml")

    assert "Subject: Launch recap" in canonical.full_text
    assert "we are the =3Dfastest" not in canonical.full_text.lower()
    assert "fastest setup in the region" in canonical.full_text


def test_an_export_saved_as_plain_text_is_still_parsed_as_email():
    """Mail clients and forwarding tools relabel .eml files; the extension still wins."""
    canonical = _email(EML_MULTIPART, mime="text/plain")

    assert canonical.input_type == "EMAIL"
    assert canonical.metadata["attachment_count"] == 2


def test_a_100_attachment_export_is_capped_and_says_what_was_dropped():
    parts = []
    boundary = "B"
    for i in range(100):
        parts.append(
            f"--{boundary}\r\nContent-Type: text/plain; name=\"note{i}.txt\"\r\n"
            f"Content-Disposition: attachment; filename=\"note{i}.txt\"\r\n\r\nx\r\n")
    body = (f"--{boundary}\r\nContent-Type: text/plain; charset=\"utf-8\"\r\n\r\n"
            "Body text here.\r\n")
    raw = ("From: a@b.example\r\nSubject: bulk\r\nMIME-Version: 1.0\r\n"
           f'Content-Type: multipart/mixed; boundary="{boundary}"\r\n\r\n'
           + body + "".join(parts) + f"--{boundary}--\r\n").encode()

    canonical = _email(raw)

    assert len([b for b in canonical.blocks if b.kind == "attachment"]) == 50
    assert any("first 50 of 100" in w for w in canonical.warnings), canonical.warnings
    # The body is still analysed: a long attachment list is not a reason to lose the review.
    assert "Body text here." in canonical.full_text


# --- capabilities -------------------------------------------------------------

def test_capabilities_reports_what_the_host_can_actually_do(client, monkeypatch):
    from app.services import media

    monkeypatch.setattr(media, "ffmpeg_available", lambda: False)
    monkeypatch.setattr(media, "whisper_available", lambda: False)

    body = client.get("/api/v1/meta/capabilities").json()

    by_type = {t["type"]: t for t in body["input_types"]}
    assert by_type["TEXT"]["enabled"] and by_type["DOCUMENT"]["enabled"]
    assert by_type["EMAIL"]["enabled"], "the .eml path must never be switched off"
    assert not by_type["VIDEO"]["enabled"] and "ffmpeg" in by_type["VIDEO"]["reason"]
    assert not by_type["AUDIO"]["enabled"] and "ffmpeg" in by_type["AUDIO"]["reason"]
    # A disabled modality points at the alternative rather than leaving a grey tab unexplained.
    assert ".eml" in body["media_alternative"]
    assert body["ai_live"] is False  # the suite runs with AI_DEV_MODE=1
    assert body["embedding_provider"] == "dev"
    assert set(body) >= {"ocr", "max_upload_mb", "ai_requests_remaining", "unindexed_knowledge"}


def test_capabilities_enables_video_only_when_the_tools_are_really_present(client, monkeypatch):
    from app.services import media

    monkeypatch.setattr(media, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(media, "whisper_available", lambda: True)

    body = client.get("/api/v1/meta/capabilities").json()
    by_type = {t["type"]: t for t in body["input_types"]}

    assert by_type["VIDEO"]["enabled"] and by_type["AUDIO"]["enabled"]
    assert by_type["AUDIO"]["reason"] == ""


def test_capabilities_names_the_speech_gap_apart_from_the_transcoding_gap(client, monkeypatch):
    monkeypatch.setattr("app.services.media.ffmpeg_available", lambda: True)
    monkeypatch.setattr("app.services.media.whisper_available", lambda: False)

    body = client.get("/api/v1/meta/capabilities").json()
    by_type = {t["type"]: t for t in body["input_types"]}

    assert by_type["VIDEO"]["enabled"]
    assert not by_type["AUDIO"]["enabled"] and "speech model" in by_type["AUDIO"]["reason"]


def test_a_review_may_be_submitted_as_email_and_the_error_says_so(client):
    """The modality is accepted at the API, so the UI's enabled tab is not a lie."""
    response = client.post("/api/v1/reviews", json={"input_type": "EMAIL", "title": "Launch email"})

    assert response.status_code == 400
    assert "EMAIL" in response.json()["detail"]


def test_index_status_and_reindex_are_the_only_way_to_fill_the_vector_gap(client, org_id, user_id, db):
    """Approved knowledge with no vector for the current provider is invisible to retrieval.

    The gap has to be a number on the screen plus one explicit call, never a silent under-retrieval
    and never a paid embedding call made from a page load.
    """
    from app.models.knowledge import Embedding, KnowledgeItem, KnowledgeVersion

    from tests import helpers

    helpers.make_rule(db, org_id, user_id, type_="FACT", title="Founded", body="Founded in 2016.")
    item = db.query(KnowledgeItem).filter(KnowledgeItem.org_id == org_id).first()
    version = db.query(KnowledgeVersion).filter(KnowledgeVersion.item_id == item.id).first()
    # Forget the vector the way switching embedding providers would have left it.
    db.query(Embedding).filter(Embedding.item_version_id == version.id).delete()
    db.commit()

    assert client.get("/api/v1/knowledge/index-status").json()["unindexed"] == 1

    result = client.post("/api/v1/knowledge/reindex?batch=50").json()

    assert result["indexed"] == 1 and result["failed"] == 0
    assert client.get("/api/v1/knowledge/index-status").json()["unindexed"] == 0


def test_reindex_is_size_bounded(client):
    assert client.post("/api/v1/knowledge/reindex?batch=0").status_code == 422
    assert client.post("/api/v1/knowledge/reindex?batch=5000").status_code == 422
