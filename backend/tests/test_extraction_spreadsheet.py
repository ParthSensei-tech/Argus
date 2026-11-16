import io

import pytest

from app.agents.orchestrator import _attach_block_location
from app.schemas.contracts import ConsolidatedFinding, SourceLocation
from app.schemas.enums import FindingCategory, FindingStatus, Severity
from app.services.extraction import block_location_at, extract_content
from app.services.storage import StorageError, validate_file


class _NoopStorage:
    def put(self, org_id, data, name):
        return f"{org_id}/{name}"


def _csv_extract(data: bytes):
    return extract_content("DOCUMENT", "org", _NoopStorage(), file_data=data, mime="text/csv", filename="q3.csv")


def test_csv_cell_level_blocks():
    canonical = _csv_extract(b"Metric,Value\nUptime,99.99%\nCustomers,500\n")
    assert canonical.extraction_status == "COMPLETE"
    assert canonical.metadata["format"] == "csv"
    cells = {b.location.cell: b for b in canonical.blocks}
    assert cells["B2"].text == "Value: 99.99%"
    assert cells["B3"].text == "Value: 500"
    assert cells["A2"].text == "Metric: Uptime"
    # offsets index into full_text
    for b in canonical.blocks:
        assert canonical.full_text[b.location.char_start:b.location.char_end] == b.text


def test_csv_alternate_delimiter():
    canonical = _csv_extract(b"Metric;Value\nUptime;99.99%\n")
    assert any(b.text == "Value: 99.99%" for b in canonical.blocks)


def test_block_location_at_maps_to_cell():
    canonical = _csv_extract(b"Metric,Value\nUptime,99.99%\n")
    blocks = [b.model_dump() for b in canonical.blocks]
    idx = canonical.full_text.find("99.99%")
    loc = block_location_at(blocks, idx)
    assert loc and loc["cell"] == "B2"


def test_orchestrator_attaches_cell_location_to_finding():
    canonical = _csv_extract(b"Metric,Value\nUptime,99.99% uptime guarantee\n")
    finding = ConsolidatedFinding(
        finding_key="f1",
        category=FindingCategory.FACTUAL_CLAIM,
        severity=Severity.MAJOR,
        status=FindingStatus.UNSUPPORTED,
        confidence=0.9,
        original_text="99.99% uptime guarantee",
        explanation="Guarantee without evidence.",
        source_location=SourceLocation(),
        kept=True,
    )
    _attach_block_location(finding, canonical.model_dump())
    assert finding.source_location.cell == "B2"
    assert finding.source_location.sheet == "Sheet1"


def test_xlsx_extraction_with_sheets():
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Claims"
    ws.append(["Claim", "Approved"])
    ws.append(["Best-in-class security", "no"])
    ws2 = wb.create_sheet("Facts")
    ws2.append(["Fact"])
    ws2.append(["Founded 2016"])
    buf = io.BytesIO()
    wb.save(buf)

    canonical = extract_content(
        "DOCUMENT", "org", _NoopStorage(), file_data=buf.getvalue(),
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="deck.xlsx",
    )
    assert canonical.extraction_status == "COMPLETE"
    assert canonical.metadata["sheets"] == ["Claims", "Facts"]
    by_sheet = {(b.location.sheet, b.location.cell): b.text for b in canonical.blocks}
    assert by_sheet[("Claims", "A2")] == "Claim: Best-in-class security"
    assert by_sheet[("Facts", "A2")] == "Fact: Founded 2016"


def test_xlsx_row_cap_warns_partial(monkeypatch):
    import app.services.extraction as ex
    from openpyxl import Workbook

    monkeypatch.setattr(ex, "MAX_SPREADSHEET_ROWS", 3)
    wb = Workbook()
    ws = wb.active
    for i in range(10):
        ws.append([f"row {i}"])
    buf = io.BytesIO()
    wb.save(buf)
    canonical = extract_content(
        "DOCUMENT", "org", _NoopStorage(), file_data=buf.getvalue(),
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="big.xlsx",
    )
    assert canonical.extraction_status == "PARTIAL"
    assert any("exceeds" in w for w in canonical.warnings)


def test_validate_file_spreadsheet_guards():
    good = b"a,b\n1,2\n"
    validate_file(good, "text/csv", "x.csv")
    with pytest.raises(StorageError):
        validate_file(b"\xff\xfe not utf8", "text/csv", "x.csv")
    # zip without xl/ members must not pass as xlsx
    import zipfile

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("word/document.xml", "<x/>")
    with pytest.raises(StorageError):
        validate_file(zbuf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "fake.xlsx")
