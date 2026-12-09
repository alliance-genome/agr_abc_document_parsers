"""Tests for .csv / .tsv / .txt supplement conversion (SCRUM-7074)."""

import gzip
from pathlib import Path

import pytest

from agr_abc_document_parsers import (
    Document,
    convert_text_to_markdown,
    extract_plain_text,
    parse_delimited,
    parse_plain_text,
    read_markdown,
    text_format_from_filename,
    text_parser,
    validate_markdown,
)
from agr_abc_document_parsers.text_parser import decode_text, is_tab_delimited


def _errors(markdown: str) -> list:
    return validate_markdown(markdown).errors


# ---------------------------------------------------------------------------
# Decoding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("gène α".encode(), "gène α"),
        (b"\xef\xbb\xbfgene", "gene"),  # UTF-8 BOM
        ("gène".encode("utf-16"), "gène"),  # UTF-16 with BOM
        ("5 µM – 10 µM".encode("cp1252"), "5 µM – 10 µM"),
        (b"caf\xe9\x81", "caf\xe9\x81"),  # 0x81 is undefined in cp1252, so Latin-1
        (b"a\r\nb\rc\x00", "a\nb\nc"),
        (gzip.compress(b"zipped"), "zipped"),
    ],
    ids=["utf8", "utf8-bom", "utf16", "cp1252", "latin1", "newlines-nul", "gzip"],
)
def test_decode_text(raw, expected):
    assert decode_text(raw) == expected


# ---------------------------------------------------------------------------
# Delimited files
# ---------------------------------------------------------------------------


def test_csv_becomes_one_table_with_a_header_row():
    content = (
        b'gene,allele,note\nunc-13,e51,"paralysed, uncoordinated"\nlin-4,e912,"has ""quotes"""\n'
    )
    md = convert_text_to_markdown(content, source_format="csv", title="Table_S1")
    assert md.splitlines()[:6] == [
        "# Table_S1",
        "",
        "| gene | allele | note |",
        "|---|---|---|",
        "| unc-13 | e51 | paralysed, uncoordinated |",
        '| lin-4 | e912 | has "quotes" |',
    ]
    assert not _errors(md)


def test_csv_with_semicolons_or_tabs_uses_that_delimiter():
    semicolons = convert_text_to_markdown(b"a;b\n1,5;2\n", source_format="csv", title="T")
    assert "| 1,5 | 2 |" in semicolons
    tabs = convert_text_to_markdown(b"a\tb\n1\t2\n", source_format="csv", title="T")
    assert "| 1 | 2 |" in tabs


def test_tsv_pads_ragged_rows_drops_blank_rows_and_escapes_pipes():
    content = b"id\tname\tvalue\n1\ta|b\n\n2\tc\t3\t\t\n"
    md = convert_text_to_markdown(content, source_format="tsv", title="T")
    assert "| 1 | a\\|b |  |" in md
    assert "| 2 | c | 3 |" in md
    assert not _errors(md)


def test_empty_delimited_file_has_only_the_title():
    doc = parse_delimited(b"\n , \n", title="Empty")
    assert doc.title == "Empty" and doc.sections == []


def test_large_tables_are_truncated_with_a_note(monkeypatch):
    monkeypatch.setattr(text_parser, "MAX_TABLE_ROWS", 3)
    monkeypatch.setattr(text_parser, "MAX_TABLE_COLUMNS", 2)
    rows = ["a,b,c"] + [f"{i},{i},{i}" for i in range(5)]
    md = convert_text_to_markdown("\n".join(rows).encode(), source_format="csv", title="T")
    assert "| 2 | 2 |" in md and "| 3 | 3 |" not in md and "| c " not in md
    assert "Table truncated: showing the first 3 of 5 data rows." in md
    assert "Table truncated: showing the first 2 of 3 columns." in md


# ---------------------------------------------------------------------------
# Plain text
# ---------------------------------------------------------------------------


def test_txt_becomes_paragraphs_split_on_blank_lines():
    content = (
        b"Strains used in this study.\nAll were grown at 20C.\n\n\nPrimers are listed below.\n"
    )
    doc = parse_plain_text(content, title="Supp_Methods")
    assert [p.text for p in doc.sections[0].paragraphs] == [
        "Strains used in this study.\nAll were grown at 20C.",
        "Primers are listed below.",
    ]


def test_txt_lines_that_look_like_markdown_blocks_stay_text():
    content = b"# comment line\n> quoted\n| not a table |\n::: fence\nplain"
    md = convert_text_to_markdown(content, source_format="txt", title="Notes")
    assert "\\# comment line" in md and "\\> quoted" in md and "\\| not a table |" in md
    assert not _errors(md)  # one H1 only
    doc = read_markdown(md)
    assert (doc.title, doc.authors) == ("Notes", [])
    assert "# comment line" in extract_plain_text(doc)


def test_first_txt_paragraph_is_body_text_not_an_author_line():
    """md_reader takes a short first line under the H1 for authors; the "Text" heading keeps
    it in the body, so embeddings (which read the Markdown back) include it."""
    md = convert_text_to_markdown(b"Smith, Jones\n\nMore text.", source_format="txt", title="T")
    doc = read_markdown(md)
    assert doc.authors == []
    assert [p.text for p in doc.sections[0].paragraphs] == ["Smith, Jones", "More text."]


def test_csv_reads_back_as_a_table():
    md = convert_text_to_markdown(b"gene,count\nunc-13,4\n", source_format="csv", title="T")
    doc = read_markdown(md)
    assert doc.authors == []
    assert [c.text for c in doc.sections[0].tables[0].rows[1]] == ["unc-13", "4"]


def test_tab_delimited_txt_becomes_a_table():
    content = b"gene\tphenotype\nunc-13\tUnc\nlin-4\tLin\n"
    assert is_tab_delimited(content.decode())
    md = convert_text_to_markdown(content, source_format="txt", title="Genes")
    assert "| gene | phenotype |" in md and "| lin-4 | Lin |" in md


@pytest.mark.parametrize(
    "text",
    ["one line\twith a tab", "prose with\tone tab\nand more prose\nand more\nand more\nlast"],
    ids=["single-line", "mostly-untabbed"],
)
def test_prose_with_stray_tabs_stays_paragraphs(text):
    assert not is_tab_delimited(text)
    assert parse_plain_text(text, title="T").sections[0].paragraphs


# ---------------------------------------------------------------------------
# API: format from file name, title, Document.load
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename, expected",
    [("Table_S1.csv", "csv"), ("s3/data.TSV.gz", "tsv"), ("readme.txt", "txt")],
)
def test_text_format_from_filename(filename, expected):
    assert text_format_from_filename(filename) == expected


def test_auto_format_and_title_come_from_the_filename():
    md = convert_text_to_markdown(gzip.compress(b"a\tb\n1\t2\n"), filename="Table_S2.tsv.gz")
    assert md.startswith("# Table_S2\n") and "| 1 | 2 |" in md


@pytest.mark.parametrize("kwargs", [{}, {"filename": "Table_S1.xls"}, {"source_format": "json"}])
def test_unknown_text_format_raises(kwargs):
    with pytest.raises(ValueError):
        convert_text_to_markdown(b"x", **kwargs)


def test_document_supplement_loads_a_csv_file(tmp_path: Path):
    path = tmp_path / "Table_S3.csv"
    path.write_bytes(b"gene,count\nunc-13,4\n")
    doc = Document().add_supplement_file(path)
    supplement = doc.supplements[0]
    assert supplement.title == "Table_S3"
    assert supplement.sections[0].tables[0].rows[1][0].text == "unc-13"
