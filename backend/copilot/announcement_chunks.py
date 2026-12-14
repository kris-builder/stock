import re
from dataclasses import dataclass

CELL_SEPARATOR = re.compile(r"(?<!\\)\|")
HEADER_RULE = re.compile(r":?-+:?")
NEW_BLOCK = re.compile(r"^ {0,3}(?:>|#{1,6}(?:\s|$)|[-+*]\s|\d+[.)]\s|(?:-\s*){3,}$|(?:\*\s*){3,}$|(?:_\s*){3,}$)")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


@dataclass(frozen=True)
class Chunk:
    markdown: str
    has_table: bool = False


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


SENTENCE_END_ZH = ("。", "！", "？", "；")
SENTENCE_END_EN = (". ", "! ", "? ")
CLAUSE_BREAK = ("，", " ")


def _find_boundary(prose: str, floor: int, end: int) -> int:
    """Choose the highest-priority natural split boundary within [floor, end)."""
    newline = prose.rfind("\n", floor, end)
    if newline >= 0:
        return newline + 1

    sentence_end = max((prose.rfind(mark, floor, end) for mark in SENTENCE_END_ZH), default=-1)
    cut = sentence_end + 1 if sentence_end >= 0 else -1
    for mark in SENTENCE_END_EN:
        pos = prose.rfind(mark, floor, end)
        if pos >= 0:
            cut = max(cut, pos + len(mark))
    if cut >= 0:
        return cut

    clause = max((prose.rfind(mark, floor, end) for mark in CLAUSE_BREAK), default=-1)
    if clause >= 0:
        return clause + 1
    return end


def prose_chunks(lines: list[str], size: int, overlap: int):
    prose = "\n".join(lines).strip()
    start = 0
    while start < len(prose):
        end = min(start + size, len(prose))
        if end < len(prose):
            # Prefer paragraph > sentence > clause/word boundary while guaranteeing progress.
            floor = max(start + size // 2, start + overlap)
            end = _find_boundary(prose, floor, end)
        yield Chunk(prose[start:end])
        if end == len(prose):
            break
        start = end - overlap


def chunk_markdown(markdown: str, *, chunk_size: int = 1000, chunk_overlap: int = 120) -> list[Chunk]:
    if not 0 <= chunk_overlap < chunk_size:
        raise ValueError("chunk_overlap must be smaller than chunk_size")
    lines = markdown.splitlines()
    output = []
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
            output.extend(prose_chunks(prose, chunk_size, chunk_overlap))
            prose.clear()
            end = index + 2
            while end < len(lines) and lines[end].strip() and not NEW_BLOCK.match(lines[end]) and not FENCE.match(lines[end]):
                if end + 1 < len(lines) and starts_table(lines[end], lines[end + 1]):
                    break
                end += 1
            output.append(Chunk("\n".join(lines[index:end]), has_table=True))
            index = end
            continue
        prose.append(line)
        index += 1
    output.extend(prose_chunks(prose, chunk_size, chunk_overlap))
    return output


def stitch_chunks(parts: list[tuple[str, bool]]) -> str:
    """Join consecutive chunks in order, deduplicating prose overlap while keeping tables intact."""
    non_empty = [(text, has_table) for text, has_table in parts if text and text.strip()]
    if not non_empty:
        return ""
    acc, prev_has_table = non_empty[0]
    for text, curr_has_table in non_empty[1:]:
        if not prev_has_table and not curr_has_table:
            max_len = min(240, len(acc), len(text))
            overlap = 0
            for length in range(max_len, 15, -1):
                if acc.endswith(text[:length]):
                    overlap = length
                    break
            acc = acc + text[overlap:] if overlap else acc + "\n\n" + text
        else:
            acc = acc + "\n\n" + text
        prev_has_table = curr_has_table
    return acc
