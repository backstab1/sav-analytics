from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

from sav_analytics.core.safe_excel import literal_workbook


def test_imported_excel_text_stays_literal_in_plain_and_merged_cells() -> None:
    contents = BytesIO()
    with literal_workbook(contents) as workbook:
        sheet = workbook.add_worksheet()
        sheet.write(0, 0, "=1+2")
        sheet.merge_range(1, 0, 1, 1, "{=1+2}")
        sheet.write(2, 0, "https://example.com/")
        sheet.write(3, 0, 42)
        sheet.write_url(4, 0, "internal:'Sheet1'!A1", string="Назад")
    with ZipFile(contents) as archive:
        root = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        assert not root.findall(".//{*}f")
        assert [node.get("t") for node in root.findall(".//{*}c")] == [
            "s", "s", "s", None, "s",
        ]
        [link] = root.findall(".//{*}hyperlink")
        assert link.get("location") == "'Sheet1'!A1"
        assert not any("sheet1.xml.rels" in name for name in archive.namelist())
