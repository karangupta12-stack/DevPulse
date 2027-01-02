"""Bounded, text-only reports. No markup interpreter, files, fonts or URL fetches."""
from collections import Counter
from textwrap import wrap

from django.http import HttpResponse
from rest_framework.exceptions import ValidationError

from .languages import LABELS, rules_for
from .comparison import trusted_snippet
from .limits import MAX_FINDINGS

MAX_EXPORT = 256 * 1024


def report_lines(scan):
    rows = list(scan.findings.all()[:MAX_FINDINGS + 1])
    rules = rules_for(scan.language)
    if (len(rows) != scan.finding_count or len(rows) > MAX_FINDINGS
            or not rules or any(r.rule_id not in rules for r in rows)):
        raise ValidationError("Unsupported report.")
    counts = Counter(rules[r.rule_id].severity for r in rows)
    yield "# Security scan"
    yield f"Project {scan.project_id}"
    yield f"Scan {scan.pk}"
    yield f"Created {scan.created_at.isoformat()} by {scan.created_by}"
    yield f"{LABELS[scan.language]} | {scan.source_bytes} bytes | {len(rows)} retained findings"
    yield "Potential issues only. Review each finding before acting."
    if scan.truncated:
        yield "WARNING: Truncated report. Counts cover retained findings only."
    yield "## Severity summary"
    yield " | ".join(f"{level} {counts[level]}" for level in ("CRITICAL", "HIGH", "MEDIUM", "LOW"))
    for index, row in enumerate(rows, 1):
        rule = rules[row.rule_id]
        yield f"## {index}. {rule.category} ({row.rule_id})"
        yield f"Line {row.line_number} | {rule.severity} | {rule.confidence} confidence"
        yield f"{rule.cwe} | OWASP {rule.owasp}"
        yield "    " + (trusted_snippet(row) or rule.snippet)
        yield rule.explanation
        yield "Suggested fix: " + rule.fix


def pdf(lines):
    # PDF 1.4 with a built-in font and literal text operators only.
    pages = [[]]
    for line in lines:
        block = wrap(line.lstrip("# "), 88)
        if len(pages[-1]) + len(block) + 1 > 54:
            pages.append([])
        pages[-1].extend(block + [""])
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages)))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
    ]
    for number, page in enumerate(pages, 1):
        stream = "BT /F1 10 Tf 14 TL 36 800 Td\n"
        for text in page + [f"Page {number} of {len(pages)}"]:
            safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream += f"({safe}) Tj T*\n"
        stream += "ET\n"
        objects.extend([
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {len(objects) + 2} 0 R >>",
            f"<< /Length {len(stream)} >>\nstream\n{stream}endstream",
        ])
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{i} 0 obj\n{obj}\nendobj\n".encode("ascii"))
    start = len(data)
    count = len(objects) + 1
    data.extend(f"xref\n0 {count}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        data.extend(f"{offset:010d} 00000 n \n".encode())
    data.extend(f"trailer\n<< /Size {count} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return bytes(data)


def attachment(scan, kind):
    lines = report_lines(scan)
    if kind == "pdf":
        data, mime = pdf(lines), "application/pdf"
    else:
        data, mime = "\n\n".join(lines).encode("ascii"), "text/markdown; charset=utf-8"
    if len(data) > MAX_EXPORT:
        raise ValidationError("Report size limit exceeded.")
    return HttpResponse(data, content_type=mime, headers={
        "Content-Disposition": f'attachment; filename="scan-{scan.pk}.{kind}"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })
