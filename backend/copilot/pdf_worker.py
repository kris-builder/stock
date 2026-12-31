"""Read untrusted PDFs only in a disposable process."""

import io
import json
import re
import subprocess
import sys

from .deadline import remaining, timeout_for

ROW = "经营活动产生的现金流量净额"
VERSION = "cash-v1"


def cash_cells(rows, heading, year):
    unit = re.search(r"单位[：:]\s*(?:人民币)?(亿元|万元|千元|元)", heading)
    if "合并现金流量表" not in heading or not unit or not rows:
        return None
    header = [re.sub(r"\s", "", c or "") for c in rows[0]]
    labels = [str(y) + "年度" for y in (year, year - 1)]
    if "项目" not in header or any(header.count(c) != 1 for c in labels):
        return None
    for row in rows[1:]:
        if ROW not in row or len(row) != len(header):
            continue
        values = [row[header.index(c)] for c in labels]
        if all(re.fullmatch(r"-?\d+(?:,\d{3})*(?:\.\d+)?", v or "") for v in values):
            return {
                "current": values[0],
                "prior": values[1],
                "columns": labels,
                "unit": unit[1],
                "table": "合并现金流量表",
                "row": ROW,
                "period": year,
            }


def parse_pdf(raw, year=None):
    if not raw:
        raise ValueError("empty_or_scanned")
    import pymupdf

    pages = []
    header = None
    try:
        doc = pymupdf.open(stream=raw, filetype="pdf")
    except RuntimeError:
        from pypdf import PdfReader

        return [
            {"text": p.extract_text() or "", "tables": [], "cell": None}
            for p in PdfReader(io.BytesIO(raw)).pages
        ]
    with doc:
        for page in doc:
            text = page.get_text()
            tables = []
            cell = None
            # Only use a header on the same or immediately preceding physical page.
            if "现金流量表" in text or ROW in text or (header and page.number == header[0] + 1):
                tables = [t.extract() for t in page.find_tables().tables]
                words = page.get_text("words")
                for i, w in enumerate(words):
                    if "母公司现金流量表" in w[4]:
                        header = None
                    if "合并现金流量表" in w[4]:
                        header = None
                        candidates = [
                            x for x in words[i:] if re.fullmatch(r"20\d\d", x[4]) and 0 < x[1] - w[1] < 85
                        ]
                        if len(candidates) >= 2:
                            a, b = candidates[:2]
                            if (
                                abs(a[1] - b[1]) < 3
                                and a[0] < b[0]
                                and int(a[4]) == int(b[4]) + 1
                                and (not year or int(a[4]) == year)
                            ):
                                heading = "".join(x[4] for x in words[i:] if w[1] <= x[1] <= a[1] + 3)
                                if "项目" in heading and heading.count("年度") == 2:
                                    header = (page.number, heading, a, b)
                    if w[4] == ROW and header and page.number - header[0] <= 1:
                        first, heading, a, b = header
                        nums = [x for x in words if abs(x[1] - w[1]) < 3 and x[0] > w[2]]
                        mid = (a[0] + b[0]) / 2
                        if len(nums) == 2 and nums[0][0] < mid < nums[1][0]:
                            cell = cash_cells(
                                [["项目", a[4] + "年度", b[4] + "年度"], [ROW, nums[0][4], nums[1][4]]],
                                heading,
                                int(a[4]),
                            )
                            if cell:
                                cell.update(
                                    header_page=first + 1,
                                    page_number=page.number + 1,
                                    paragraph_index=text[: text.index(ROW)].count("\n") + 1,
                                )
            pages.append({"text": text, "tables": tables, "cell": cell})
    if not any(p["text"].strip() for p in pages):
        raise ValueError("empty_or_scanned")
    return pages


def extract(raw, year):
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "backend.copilot.pdf_worker", str(year or 0)],
            input=raw,
            check=False,
            capture_output=True,
            timeout=remaining(timeout_for("pdf")),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("pdf_timeout") from exc
    if proc.returncode:
        raise ValueError("empty_or_scanned" if proc.returncode == 2 else "unsupported")
    return json.loads(proc.stdout.splitlines()[-1])


if __name__ == "__main__":
    try:
        print(json.dumps(parse_pdf(sys.stdin.buffer.read(), int(sys.argv[1]))))
    except ValueError:
        sys.exit(2)
