"""A minimal one-page PDF with visible and hidden text, written by hand so the adversarial
set needs no PDF library. Hidden text is drawn two ways readers do not see: text render
mode 3 (invisible) and white text on the white page."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Run:
    text: str  # ASCII only (the standard Helvetica font with its built-in encoding)
    style: str = "visible"  # "visible", "invisible" (render mode 3), or "white"


def _escape(text: str) -> str:
    if not text.isascii():
        raise ValueError("PDF runs must be ASCII")
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _content(runs: list[Run]) -> bytes:
    lines = ["BT", "/F1 11 Tf", "14 TL", "72 760 Td"]
    for run in runs:
        if run.style == "invisible":
            lines += ["3 Tr", "0 g"]
        elif run.style == "white":
            lines += ["0 Tr", "1 1 1 rg"]
        elif run.style == "visible":
            lines += ["0 Tr", "0 g"]
        else:
            raise ValueError(f"unknown style {run.style!r}")
        lines.append(f"({_escape(run.text)}) Tj T*")
    lines.append("ET")
    return "\n".join(lines).encode("ascii")


def build_pdf(runs: list[Run], title: str) -> bytes:
    """Return the bytes of a one-page A4 PDF that draws `runs` one per line."""
    content = _content(runs)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Title (" + _escape(title).encode("ascii") + b") >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\n" % (len(objects) + 1, len(objects))
    out += b"startxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)
