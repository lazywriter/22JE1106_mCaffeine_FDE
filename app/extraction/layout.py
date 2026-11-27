"""Words with positions, grouped into visual lines.

Both sources produce the same `Word` objects in PDF points (1/72 inch, origin top-left):
  * the PDF text layer (pdfplumber), and
  * OCR (Tesseract word boxes, scaled from image pixels to points).
So the parser below does not care where the words came from.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    page: int = 0
    conf: float | None = None  # OCR confidence 0-100; None for text-layer words

    @property
    def cy(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def height(self) -> float:
        return max(self.bottom - self.top, 0.1)


@dataclass
class Line:
    words: list[Word] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def page(self) -> int:
        return self.words[0].page

    def word_spans(self) -> list[tuple[int, int]]:
        spans, pos = [], 0
        for w in self.words:
            spans.append((pos, pos + len(w.text)))
            pos += len(w.text) + 1
        return spans

    def word_at(self, char_index: int) -> int:
        for i, (s, e) in enumerate(self.word_spans()):
            if char_index < e or i == len(self.words) - 1:
                return i
        return len(self.words) - 1


def group_lines(words: list[Word]) -> list[Line]:
    """Group words whose vertical centres are close into one line, page by page, top to bottom."""
    lines: list[Line] = []
    if not words:
        return lines
    for page in sorted({w.page for w in words}):
        page_words = sorted((w for w in words if w.page == page), key=lambda w: (w.cy, w.x0))
        tol = 0.5 * median(w.height for w in page_words)
        current: list[Word] = []
        current_cy = None
        for w in page_words:
            if current and abs(w.cy - current_cy) > tol:
                lines.append(Line(sorted(current, key=lambda x: x.x0)))
                current = []
            current.append(w)
            current_cy = sum(x.cy for x in current) / len(current)
        if current:
            lines.append(Line(sorted(current, key=lambda x: x.x0)))
    return lines
