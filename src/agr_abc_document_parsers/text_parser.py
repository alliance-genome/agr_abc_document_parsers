"""Parse plain-text and delimited supplements (.csv / .tsv / .txt) into the Document model.

Delimited files map onto the same slice of the model as a one-sheet Excel
workbook: a single :class:`Section` holding one :class:`Table` whose first
non-empty row is the header.  Plain text becomes paragraphs, split on blank
lines, under a "Text" heading (directly under the H1, md_reader would take
the first paragraph for the author line); a ``.txt`` file that is really tab-delimited (every data line has the
same number of tabs) is parsed as a table instead, since many "txt"
supplements are tab-separated gene or strain lists.

Bytes may be gzip-compressed.  The encoding is detected from a byte-order
mark, then UTF-8, then Windows-1252 / Latin-1, so a file from any common
spreadsheet export decodes without errors.

Large tables are capped (:data:`MAX_TABLE_ROWS` x :data:`MAX_TABLE_COLUMNS`);
the Markdown then says how many rows/columns were left out.  Callers that
want a size limit on the input itself (ABC classes text supplements over
0.5 MB as ``htp_supplement`` and does not convert them) apply it before
calling.
"""

from __future__ import annotations

import csv
import gzip
import io
import re
from collections import Counter

from agr_abc_document_parsers.models import Document, Paragraph, Section, Table, TableCell

TEXT_FORMATS = ("csv", "tsv", "txt")

MAX_TABLE_ROWS = 10_000
MAX_TABLE_COLUMNS = 200

# Lines sampled to decide whether a .txt file is tab-delimited.
_SNIFF_LINES = 200
# Share of sampled lines that must have the most common (non-zero) tab count.
_TAB_TABLE_MIN_SHARE = 0.9
_CSV_DELIMITERS = (",", "\t", ";")

_GZIP_MAGIC = b"\x1f\x8b"
# Heading of the section holding a .txt file's paragraphs.
TEXT_SECTION_HEADING = "Text"
_BLANK_LINES_RE = re.compile(r"\n[ \t]*\n+")
# A line that Markdown would read as a heading, quote, table row or fenced
# block; such lines are backslash-escaped so the text stays a paragraph (a
# "# comment" line must not become a second H1).
_BLOCK_MARKER_RE = re.compile(r"^(\s{0,3})([#>|]|:::)")


def decode_text(content: bytes) -> str:
    """Decode text-file bytes (optionally gzip-compressed) to a string.

    Tries a byte-order mark (UTF-8, UTF-16), then strict UTF-8, then
    Windows-1252, then Latin-1, which accepts any byte.  Line endings are
    normalised to ``\\n`` and NUL characters are dropped.
    """
    if content[:2] == _GZIP_MAGIC:
        content = gzip.decompress(content)
    if content.startswith(b"\xef\xbb\xbf"):
        text = content[3:].decode("utf-8", errors="replace")
    elif content.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = content.decode("utf-16", errors="replace")
    else:
        for encoding in ("utf-8", "cp1252", "latin-1"):
            try:
                text = content.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")


def is_tab_delimited(text: str) -> bool:
    """True when most lines of *text* have the same, non-zero number of tabs."""
    lines = [line for line in text.split("\n") if line.strip()][:_SNIFF_LINES]
    if len(lines) < 2:
        return False
    counts = Counter(line.count("\t") for line in lines)
    tabs, lines_with_tabs = counts.most_common(1)[0]
    return tabs > 0 and lines_with_tabs / len(lines) >= _TAB_TABLE_MIN_SHARE


def _csv_delimiter(text: str) -> str:
    """The delimiter of a .csv file: comma unless its header line has more tabs or semicolons."""
    header = next((line for line in text.split("\n") if line.strip()), "")
    best = max(_CSV_DELIMITERS, key=header.count)
    return best if header.count(best) > 0 else ","


def parse_delimited(
    content: bytes | str,
    delimiter: str = ",",
    title: str = "",
    source_format: str = "csv",
) -> Document:
    """Parse a delimited text file into a Document with one table.

    Args:
        content: Raw bytes (optionally gzipped) or already-decoded text.
        delimiter: Field separator; quoting follows RFC 4180 (``csv`` module).
        title: Document title (the supplement's display name).
        source_format: Recorded on the Document ('csv', 'tsv' or 'txt').

    Raises:
        ValueError: If the text cannot be parsed as delimited data.
    """
    text = decode_text(content) if isinstance(content, bytes) else content
    doc = Document(title=title, source_format=source_format)
    try:
        rows = [
            [cell.strip() for cell in row]
            for row in csv.reader(io.StringIO(text), delimiter=delimiter)
        ]
    except csv.Error as e:
        raise ValueError(f"Not valid delimited text: {e}") from e
    rows = [_trim_trailing_empty(row) for row in rows]
    rows = [row for row in rows if row]
    if not rows:
        return doc

    notes = []
    if len(rows) > MAX_TABLE_ROWS + 1:  # + header row
        notes.append(
            f"Table truncated: showing the first {MAX_TABLE_ROWS:,} of {len(rows) - 1:,} data rows."
        )
        rows = rows[: MAX_TABLE_ROWS + 1]
    columns = max(len(row) for row in rows)
    if columns > MAX_TABLE_COLUMNS:
        notes.append(
            f"Table truncated: showing the first {MAX_TABLE_COLUMNS:,} of {columns:,} columns."
        )
        rows = [row[:MAX_TABLE_COLUMNS] for row in rows]

    table = Table(
        rows=[
            [TableCell(text=cell, is_header=(row_idx == 0)) for cell in row]
            for row_idx, row in enumerate(rows)
        ],
        foot_notes=notes,
    )
    doc.sections.append(Section(tables=[table]))
    return doc


def parse_plain_text(content: bytes | str, title: str = "") -> Document:
    """Parse a .txt supplement into a Document.

    A tab-delimited file (see :func:`is_tab_delimited`) becomes a table;
    anything else becomes paragraphs split on blank lines, with the line
    breaks inside a paragraph kept, in a section headed
    :data:`TEXT_SECTION_HEADING`.
    """
    text = decode_text(content) if isinstance(content, bytes) else content
    if is_tab_delimited(text):
        return parse_delimited(text, delimiter="\t", title=title, source_format="txt")

    doc = Document(title=title, source_format="txt")
    paragraphs = [
        Paragraph(text=_escape_block_markers(block.strip("\n")))
        for block in _BLANK_LINES_RE.split(text)
        if block.strip()
    ]
    if paragraphs:
        doc.sections.append(Section(heading=TEXT_SECTION_HEADING, level=1, paragraphs=paragraphs))
    return doc


def parse_text(content: bytes, source_format: str, title: str = "") -> Document:
    """Parse a .csv, .tsv or .txt file into a Document.

    Args:
        content: Raw bytes, optionally gzip-compressed.
        source_format: 'csv', 'tsv' or 'txt'.
        title: Document title (the supplement's display name).

    Raises:
        ValueError: If *source_format* is not a text format.
    """
    if source_format == "csv":
        text = decode_text(content)
        return parse_delimited(text, delimiter=_csv_delimiter(text), title=title)
    if source_format == "tsv":
        return parse_delimited(content, delimiter="\t", title=title, source_format="tsv")
    if source_format == "txt":
        return parse_plain_text(content, title=title)
    raise ValueError(f"Unknown text format: {source_format}")


def _trim_trailing_empty(row: list[str]) -> list[str]:
    while row and not row[-1]:
        row = row[:-1]
    return row


def _escape_block_markers(paragraph: str) -> str:
    return "\n".join(_BLOCK_MARKER_RE.sub(r"\1\\\2", line) for line in paragraph.split("\n"))
