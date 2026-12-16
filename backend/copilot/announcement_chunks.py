import re
from dataclasses import dataclass

from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

CELL_SEPARATOR = re.compile(r"(?<!\\)\|")
HEADER_RULE = re.compile(r":?-+:?")
NEW_BLOCK = re.compile(r"^ {0,3}(?:>|#{1,6}(?:\s|$)|[-+*]\s|\d+[.)]\s|(?:-\s*){3,}$|(?:\*\s*){3,}$|(?:_\s*){3,}$)")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")

# Chinese/English separator hierarchy passed directly into official LangChain RecursiveCharacterTextSplitter:
# English sentence marks require trailing whitespace so decimals (25.00%) and tickers (600519.SH) stay intact.
SEPARATORS: list[str] = ["\n\n", "\n", "。", "！", "？", "；", ". ", "! ", "? ", "，", " ", ""]
HEADER_KEYS: tuple[str, ...] = ("h1", "h2", "h3", "h4", "h5", "h6")
HEADER_SPLITTER = MarkdownHeaderTextSplitter(
    headers_to_split_on=[("#" * level, f"h{level}") for level in range(1, 7)],
    strip_headers=False,
)


@dataclass(frozen=True)
class Chunk:
    markdown: str
    has_table: bool = False
    section_path: str = ""


@dataclass(frozen=True)
class ParentWithChildren:
    parent: Chunk
    children: list[Chunk]


def cells(line: str) -> list[str]:
    parts = CELL_SEPARATOR.split(line.strip())
    if parts and not parts[0]:
        parts.pop(0)
    if parts and not parts[-1]:
        parts.pop()
    return parts


def starts_table(header: str, rule: str) -> bool:
    if header.startswith(("    ", "\t")) or rule.startswith(("    ", "\t")):
        return False
    columns = cells(header)
    delimiters = cells(rule)
    return bool(
        (CELL_SEPARATOR.search(header) or CELL_SEPARATOR.search(rule))
        and columns and len(columns) == len(delimiters)
        and all(HEADER_RULE.fullmatch(column.strip()) for column in delimiters)
    )


def _prose_splitter(chunk_size: int, chunk_overlap: int) -> RecursiveCharacterTextSplitter:
    return RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=SEPARATORS,
        keep_separator="end",
    )


def _split_tables_and_prose(section_text: str) -> list[tuple[str, bool]]:
    """Financial-domain safeguard: isolate intact Markdown tables outside code fences
    so RecursiveCharacterTextSplitter never splits table headers from numeric rows."""
    lines = section_text.splitlines()
    segments: list[tuple[str, bool]] = []
    prose: list[str] = []
    fence = ""
    index = 0

    while index < len(lines):
        line = lines[index]
        marker = FENCE.match(line)
        if marker:
            opening = marker[1]
            if not fence:
                fence = opening
            elif opening.startswith(fence) and not line[marker.end():].strip():
                fence = ""

        if not marker and not fence and index + 1 < len(lines) and starts_table(line, lines[index + 1]):
            prose_text = "\n".join(prose).strip()
            if prose_text:
                segments.append((prose_text, False))
            prose.clear()
            end = index + 2
            while end < len(lines):
                # LangChain MarkdownHeaderTextSplitter collapses blank lines (\n\n) into trailing "  " on the prior line.
                if lines[end - 1].endswith("  "):
                    break
                if not lines[end].strip() or NEW_BLOCK.match(lines[end]) or FENCE.match(lines[end]):
                    break
                if end + 1 < len(lines) and starts_table(lines[end], lines[end + 1]):
                    break
                end += 1
            table_lines = [row[:-2] if row.endswith("  ") else row for row in lines[index:end]]
            segments.append(("\n".join(table_lines), True))
            index = end
            continue

        prose.append(line)
        index += 1

    prose_text = "\n".join(prose).strip()
    if prose_text:
        segments.append((prose_text, False))
    return segments


def chunk_markdown(
    markdown: str,
    *,
    chunk_size: int = 1000,
    chunk_overlap: int = 120,
) -> list[Chunk]:
    """Split Markdown via official LangChain MarkdownHeaderTextSplitter + RecursiveCharacterTextSplitter,
    with intact financial Markdown table preservation."""
    if not 0 <= chunk_overlap < chunk_size:
        raise ValueError("chunk_overlap must be smaller than chunk_size")
    if not markdown or not markdown.strip():
        return []

    splitter = _prose_splitter(chunk_size, chunk_overlap)
    output: list[Chunk] = []
    for doc in HEADER_SPLITTER.split_text(markdown):
        section_path = " > ".join(
            str(doc.metadata[key]).strip()
            for key in HEADER_KEYS
            if key in doc.metadata and str(doc.metadata[key]).strip()
        )
        for text, is_table in _split_tables_and_prose(doc.page_content):
            if is_table:
                output.append(Chunk(text, has_table=True, section_path=section_path))
            else:
                for piece in splitter.split_text(text):
                    stripped = piece.strip()
                    if stripped:
                        output.append(Chunk(stripped, has_table=False, section_path=section_path))
    return output


def split_parent_child(
    markdown: str,
    *,
    parent_size: int = 1500,
    parent_overlap: int = 150,
    child_size: int = 400,
    child_overlap: int = 60,
) -> list[ParentWithChildren]:
    """Two-level Parent-Child splitter using official LangChain splitters.

    Stage 1 splits broad parents (header hierarchy + intact tables).
    Stage 2 splits prose parents via official RecursiveCharacterTextSplitter and inherits parent.section_path.
    """
    if not 0 <= child_overlap < child_size:
        raise ValueError("child_overlap must be smaller than child_size")
    parents = chunk_markdown(markdown, chunk_size=parent_size, chunk_overlap=parent_overlap)
    child_splitter = _prose_splitter(child_size, child_overlap)
    groups: list[ParentWithChildren] = []
    for parent in parents:
        if parent.has_table:
            children = [parent]
        else:
            children = [
                Chunk(piece.strip(), has_table=False, section_path=parent.section_path)
                for piece in child_splitter.split_text(parent.markdown)
                if piece.strip()
            ]
        groups.append(ParentWithChildren(parent=parent, children=children))
    return groups
