"""Intermediate document model for XML-to-Markdown conversion."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Union

# Type alias: accepted input for loading methods.
#   str  -> Markdown text
#   bytes -> XML (TEI or JATS) or an Office file (.xlsx / .docx),
#            optionally gzip-compressed
DocumentInput = Union[str, bytes]

# Accepted values for the ``format`` parameter.
Format = Literal["auto", "tei", "jats", "markdown", "xlsx", "docx", "csv", "tsv", "txt"]

# ---------------------------------------------------------------------------
# Figure anchor ID generation
# ---------------------------------------------------------------------------

_ANCHOR_STRIP_RE = re.compile(r"[.:]+$")
_ANCHOR_COLLAPSE_RE = re.compile(r"-{2,}")
_ANCHOR_NONALNUM_RE = re.compile(r"[^a-z0-9]+")


def figure_anchor_id(label: str) -> str:
    """Convert a figure label to a URL-safe Markdown anchor ID.

    Examples:
        >>> figure_anchor_id("Figure 1")
        'figure-1'
        >>> figure_anchor_id("Fig. 1")
        'fig-1'
    """
    if not label:
        return ""
    s = _ANCHOR_STRIP_RE.sub("", label).strip()
    s = s.lower()
    s = _ANCHOR_NONALNUM_RE.sub("-", s)
    s = _ANCHOR_COLLAPSE_RE.sub("-", s)
    s = s.strip("-")
    return s


# ---------------------------------------------------------------------------
# Figure collection helper (used by both JATS and TEI parsers)
# ---------------------------------------------------------------------------

_FIG_NUM_RE = re.compile(r"(\d+)")


def _collect_figures_to_doc(doc: Document) -> None:
    """Move all section-level figures into doc.figures and sort by label number.

    Called at the end of both ``parse_jats()`` and ``parse_tei()`` to
    consolidate figures from sections and back-matter into the
    document-level list.
    """
    collected: list[Figure] = []

    def _walk_sections(sections: list[Section]) -> None:
        for section in sections:
            collected.extend(section.figures)
            section.figures = []
            _walk_sections(section.subsections)

    _walk_sections(doc.sections)
    _walk_sections(doc.back_matter)

    # Merge: section-collected figures first, then existing doc.figures
    all_figs = collected + doc.figures
    doc.figures = []

    # Deduplicate by label (keep first occurrence)
    seen_labels: set[str] = set()
    for fig in all_figs:
        key = fig.label.rstrip(".:").strip().lower()
        if key and key in seen_labels:
            continue
        if key:
            seen_labels.add(key)
        doc.figures.append(fig)

    # Sort: main figures by number, then supplementary by number
    def _sort_key(fig: Figure) -> tuple[int, int]:
        label = fig.label.lower()
        is_supp = 1 if "supplement" in label or label.startswith("s") else 0
        m = _FIG_NUM_RE.search(fig.label)
        num = int(m.group(1)) if m else 9999
        return (is_supp, num)

    doc.figures.sort(key=_sort_key)


@dataclass
class Author:
    given_name: str = ""
    surname: str = ""
    email: str = ""
    orcid: str = ""
    affiliations: list[str] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)  # CRediT roles


@dataclass
class InlineRef:
    """An inline citation reference like [1] or (Author, 2024)."""

    text: str = ""
    target: str = ""  # e.g., "#b12" pointing to a biblStruct


@dataclass
class NamedContent:
    """An annotated text span from <named-content> or <styled-content>."""

    text: str = ""
    content_type: str = ""


@dataclass(frozen=True)
class SourceProvenance:
    """Optional native-source identity and ordered PDF page coordinates."""

    native_id: str = ""
    page_numbers: tuple[int, ...] = ()


@dataclass(frozen=True)
class MarkdownSourceSpan:
    """A TEI-backed, half-open UTF-8 byte interval in emitted Markdown."""

    byte_start: int
    byte_end: int
    page_numbers: tuple[int, ...]
    native_id: str = ""
    kind: str = ""


@dataclass(frozen=True)
class MarkdownEmission:
    """Canonical ABC Markdown plus its additive native-source sidecar data."""

    markdown: str
    spans: tuple[MarkdownSourceSpan, ...] = ()


@dataclass
class Paragraph:
    text: str = ""
    refs: list[InlineRef] = field(default_factory=list)
    named_content: list[NamedContent] = field(default_factory=list)
    provenance: SourceProvenance = field(
        default_factory=SourceProvenance,
        compare=False,
        repr=False,
    )


@dataclass
class Figure:
    label: str = ""  # "Figure 1" or "Fig. 1"
    caption: str = ""  # caption title (from <title> inside <caption>)
    caption_paragraphs: list[str] = field(default_factory=list)  # body <p>s
    alt_text: str = ""  # alternative text from <alt-text> / <graphic>
    attrib: str = ""  # attribution / source text from <attrib>
    graphic_url: str = ""  # image ref (preserved for downstream; not in Markdown)
    doi: str = ""  # figure-level DOI (from <object-id pub-id-type="doi">)
    provenance: SourceProvenance = field(
        default_factory=SourceProvenance,
        compare=False,
        repr=False,
    )


@dataclass
class TableCell:
    text: str = ""
    is_header: bool = False
    align: str = ""  # "left", "center", "right", "justify", "char"


@dataclass
class Table:
    label: str = ""  # "Table 1"
    caption: str = ""
    foot_notes: list[str] = field(default_factory=list)
    rows: list[list[TableCell]] = field(default_factory=list)
    provenance: SourceProvenance = field(
        default_factory=SourceProvenance,
        compare=False,
        repr=False,
    )


@dataclass
class Formula:
    text: str = ""
    label: str = ""
    provenance: SourceProvenance = field(
        default_factory=SourceProvenance,
        compare=False,
        repr=False,
    )


@dataclass
class ListBlock:
    items: list[str] = field(default_factory=list)
    ordered: bool = False
    title: str = ""
    provenance: SourceProvenance = field(
        default_factory=SourceProvenance,
        compare=False,
        repr=False,
    )


@dataclass
class SecondaryAbstract:
    abstract_type: str = ""  # "summary", "executive-summary", "toc", etc.
    label: str = ""  # "Author Summary", "eLife Digest", etc.
    paragraphs: list[Paragraph] = field(default_factory=list)


@dataclass
class FundingEntry:
    funder: str = ""
    award_ids: list[str] = field(default_factory=list)


@dataclass
class Section:
    heading: str = ""
    number: str = ""  # "1", "1.1", etc. from <head n="...">
    level: int = 1  # nesting depth -> Markdown heading level
    paragraphs: list[Paragraph] = field(default_factory=list)
    figures: list[Figure] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    formulas: list[Formula] = field(default_factory=list)
    lists: list[ListBlock] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    subsections: list[Section] = field(default_factory=list)
    is_boxed: bool = False  # True when from <boxed-text>
    heading_provenance: SourceProvenance = field(
        default_factory=SourceProvenance,
        compare=False,
        repr=False,
    )


@dataclass
class Reference:
    """A single entry in the bibliography."""

    index: int = 0
    authors: list[str] = field(default_factory=list)  # "Surname FN" format
    editors: list[str] = field(default_factory=list)
    title: str = ""
    chapter_title: str = ""  # part-title for book chapters
    journal: str = ""
    publisher: str = ""
    publisher_loc: str = ""
    conference: str = ""  # conf-name / meeting
    volume: str = ""
    issue: str = ""
    pages: str = ""
    year: str = ""
    doi: str = ""
    pmid: str = ""
    pmcid: str = ""
    ext_links: list[str] = field(default_factory=list)  # URLs from ext-link/ptr
    comment: str = ""  # free-text annotation (e.g., "In press", "Epub ahead of print")
    edition: str = ""  # book edition
    provenance: SourceProvenance = field(
        default_factory=SourceProvenance,
        compare=False,
        repr=False,
    )


@dataclass
class Document:
    title: str = ""
    authors: list[Author] = field(default_factory=list)
    abstract: list[Paragraph] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    doi: str = ""
    pmid: str = ""
    pmcid: str = ""
    journal: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""
    pub_date: str = ""  # ISO-ish: "2014-02-06" or "2014-02" or "2014"
    license: str = ""
    sections: list[Section] = field(default_factory=list)
    figures: list[Figure] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    references: list[Reference] = field(default_factory=list)
    acknowledgments: str = ""
    back_matter: list[Section] = field(default_factory=list)
    source_format: str = ""  # "tei" or "jats"
    supplements: list[Document] = field(default_factory=list)
    secondary_abstracts: list[SecondaryAbstract] = field(default_factory=list)
    sub_articles: list[Document] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    article_type: str = ""  # e.g., "decision-letter", "reply", "editor-report"
    funding: list[FundingEntry] = field(default_factory=list)
    funding_statement: str = ""
    data_availability: str = ""
    author_notes: list[str] = field(default_factory=list)
    competing_interests: str = ""
    received_date: str = ""  # ISO-ish: "2014-02-06" or "2014-02"
    accepted_date: str = ""  # ISO-ish: "2014-02-06" or "2014-02"
    copyright: str = ""  # copyright statement text
    license_url: str = ""  # license URL (e.g., Creative Commons)
    self_uri: str = ""  # article self-URI (e.g., PDF link)
    trans_titles: list[str] = field(default_factory=list)  # translated titles
    counts: dict[str, int] = field(default_factory=dict)  # page-count, fig-count, etc.
    title_provenance: SourceProvenance = field(
        default_factory=SourceProvenance,
        compare=False,
        repr=False,
    )
    acknowledgments_provenance: SourceProvenance = field(
        default_factory=SourceProvenance,
        compare=False,
        repr=False,
    )
    acknowledgments_heading_provenance: SourceProvenance = field(
        default_factory=SourceProvenance,
        compare=False,
        repr=False,
    )

    # -- Loading methods ---------------------------------------------------

    def load_main(
        self,
        data: DocumentInput,
        format: Format = "auto",
        title: str = "",
    ) -> Document:
        """Parse *data* and overwrite all main-document fields.

        Existing supplements are preserved unless the parsed data itself
        contains supplements.

        Args:
            data: The document to load.

                * ``str`` — treated as ABC-format Markdown text.
                * ``bytes`` — treated as XML (TEI or JATS) or as an Office
                  file (``.xlsx`` / ``.docx``).  Gzip-compressed bytes are
                  decompressed automatically.

            format: Parser selection.

                * ``"auto"`` (default) — ``str`` → Markdown parser;
                  ``bytes`` → ZIP packages are sniffed for Excel/Word,
                  otherwise TEI vs JATS is detected from the XML root.
                * ``"tei"`` — GROBID TEI XML parser (requires ``bytes``).
                * ``"jats"`` — PMC nXML / JATS parser (requires ``bytes``).
                * ``"xlsx"`` — Excel workbook parser (requires ``bytes``).
                * ``"docx"`` — Word document parser (requires ``bytes``).
                * ``"markdown"`` — ABC Markdown parser (requires ``str``).

            title: Document title for Office inputs, which carry no
                reliable title of their own (typically the supplement's
                display name).  Ignored for XML and Markdown inputs.

        Returns:
            ``self``, for method chaining.

        Example::

            doc = Document()
            doc.load_main(open("paper.nxml.gz", "rb").read())
            doc.load_main(open("paper.md").read(), format="markdown")
        """
        parsed = _parse_content(data, format, title=title)
        old_supplements = self.supplements
        for fld in self.__dataclass_fields__:
            setattr(self, fld, getattr(parsed, fld))
        if not parsed.supplements and old_supplements:
            self.supplements = old_supplements
        return self

    def add_supplement(
        self,
        data: DocumentInput,
        format: Format = "auto",
        title: str = "",
    ) -> Document:
        """Parse *data* as a supplement and append to :attr:`supplements`.

        Args:
            data: Supplement content.

                * ``str`` — ABC-format Markdown text.
                * ``bytes`` — XML (TEI or JATS) or an Office file
                  (``.xlsx`` / ``.docx``), optionally gzip-compressed.

            format: Parser selection (same options as :meth:`load_main`).
            title: Title for Office inputs (the supplement's display name).

        Returns:
            ``self``, for method chaining.

        Example::

            doc.add_supplement(open("supp1.nxml.gz", "rb").read())
            doc.add_supplement(open("supp2.md").read())
            doc.add_supplement(open("Table_S1.xlsx", "rb").read(), title="Table S1")
        """
        self.supplements.append(_parse_content(data, format, title=title))
        return self

    def add_supplements(
        self,
        items: list[DocumentInput],
        format: Format = "auto",
    ) -> Document:
        """Parse multiple supplements and append to :attr:`supplements`.

        Args:
            items: List of supplement contents.  Each element is either
                a ``str`` (Markdown) or ``bytes`` (XML or Office file,
                optionally gzipped).
            format: Parser selection, applied to every item.
                ``"auto"`` detects format per item.

        Returns:
            ``self``, for method chaining.

        Example::

            doc.add_supplements([
                open("supp1.nxml.gz", "rb").read(),
                open("supp2.md").read(),
            ])
        """
        for item in items:
            self.add_supplement(item, format=format)
        return self

    # -- File-based loading methods ----------------------------------------

    def load_main_file(
        self,
        path: str | Path,
        format: Format = "auto",
        title: str = "",
    ) -> Document:
        """Read a file from disk and load it as the main document.

        The format is determined from the file extension when
        ``format="auto"``:

        * ``.tei``, ``.tei.gz`` → TEI parser
        * ``.nxml``, ``.nxml.gz``, ``.xml``, ``.xml.gz`` → JATS parser
        * ``.xlsx``, ``.xlsm`` (``.gz`` ok) → Excel parser
        * ``.docx``, ``.docm`` (``.gz`` ok) → Word parser
        * ``.md`` → Markdown parser
        * ``.gz`` (other) → auto-detect from the content

        Args:
            path: Path to the file (str or ``pathlib.Path``).
            format: Parser override.  ``"auto"`` detects from extension.
            title: Title for Office files.  Defaults to the file name
                without its extension (``Table_S1.xlsx`` → ``Table_S1``).

        Returns:
            ``self``, for method chaining.

        Example::

            doc = Document()
            doc.load_main_file("paper.nxml.gz")
            doc.load_main_file("/data/papers/12345.md")
        """
        data, resolved_format, title = _read_file(path, format, title)
        return self.load_main(data, format=resolved_format, title=title)

    def add_supplement_file(
        self,
        path: str | Path,
        format: Format = "auto",
        title: str = "",
    ) -> Document:
        """Read a file from disk and append it as a supplement.

        See :meth:`load_main_file` for format detection rules.

        Args:
            path: Path to the supplement file.
            format: Parser override.
            title: Title for Office files (defaults to the file name stem).

        Returns:
            ``self``, for method chaining.
        """
        data, resolved_format, title = _read_file(path, format, title)
        return self.add_supplement(data, format=resolved_format, title=title)

    def add_supplement_files(
        self,
        paths: list[str | Path],
        format: Format = "auto",
    ) -> Document:
        """Read multiple files from disk and append each as a supplement.

        Args:
            paths: List of file paths.
            format: Parser override, applied to every file.

        Returns:
            ``self``, for method chaining.

        Example::

            doc.add_supplement_files([
                "supp1.nxml.gz",
                "supp2.tei.gz",
                "supp3.md",
            ])
        """
        for p in paths:
            self.add_supplement_file(p, format=format)
        return self


# -- File extension to format mapping -------------------------------------

_EXT_FORMAT_MAP: dict[str, Format] = {
    ".tei": "tei",
    ".nxml": "jats",
    ".xml": "jats",
    ".md": "markdown",
    ".xlsx": "xlsx",
    ".xlsm": "xlsx",
    ".docx": "docx",
    ".docm": "docx",
    ".csv": "csv",
    ".tsv": "tsv",
    ".txt": "txt",
}

_OFFICE_FORMATS = ("xlsx", "docx")
_TEXT_FORMATS = ("csv", "tsv", "txt")


def _resolve_format_from_path(path: Path) -> Format:
    """Guess the parser format from a file's extension."""
    suffixes = path.suffixes  # e.g. ['.tei', '.gz'] or ['.nxml'] or ['.md']
    # Strip trailing .gz
    exts = [s for s in suffixes if s.lower() != ".gz"]
    if exts:
        fmt = _EXT_FORMAT_MAP.get(exts[-1].lower())
        if fmt is not None:
            return fmt
    return "auto"


def _read_file(
    path: str | Path,
    format: Format,
    title: str = "",
) -> tuple[DocumentInput, Format, str]:
    """Read a file and resolve its format and (for Office files) title.

    Returns (data, format, title) where data is ``str`` for Markdown files
    and ``bytes`` otherwise.  *title* is filled from the file name for
    Office formats when not given; other formats leave it untouched.
    """
    path = Path(path)
    if format == "auto":
        format = _resolve_format_from_path(path)
    if format == "markdown":
        return path.read_text(encoding="utf-8"), format, title
    data = path.read_bytes()
    if not title:
        from agr_abc_document_parsers.converter import is_zip, office_display_name

        if format in _OFFICE_FORMATS + _TEXT_FORMATS or (format == "auto" and is_zip(data)):
            title = office_display_name(path.name)
    return data, format, title


def _parse_content(data: DocumentInput, format: Format, title: str = "") -> Document:
    """Dispatch *data* to the correct parser.

    Imports are deferred to avoid circular dependencies (models is imported
    by every parser module).
    """
    if isinstance(data, str):
        if format in ("auto", "markdown"):
            from agr_abc_document_parsers.md_reader import read_markdown

            return read_markdown(data)
        raise ValueError(f"str input requires format='markdown' or 'auto', got '{format}'")

    # bytes — may be gzipped XML
    if format == "markdown":
        raise ValueError("format='markdown' requires str input, got bytes")

    if format == "auto":
        from agr_abc_document_parsers.converter import detect_format

        detected = detect_format(data)
    else:
        detected = format

    if detected == "tei":
        from agr_abc_document_parsers.tei_parser import parse_tei

        return parse_tei(data)
    if detected == "jats":
        from agr_abc_document_parsers.jats_parser import parse_jats

        return parse_jats(data)
    if detected in _OFFICE_FORMATS:
        from agr_abc_document_parsers.converter import parse_office

        return parse_office(data, source_format=detected, title=title)
    if detected in _TEXT_FORMATS:
        from agr_abc_document_parsers.text_parser import parse_text

        return parse_text(data, source_format=detected, title=title)

    raise ValueError(f"Unknown format: '{detected}'")
