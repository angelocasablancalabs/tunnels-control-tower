"""Passo 1 — raccolta deterministica delle fonti ufficiali (nessun modello coinvolto).

Le pagine HTML vengono ridotte a testo pulito; le pagine "hub" vengono usate per
trovare i PDF del periodo corrente, scaricati in memoria. Una fonte che fallisce
non interrompe le altre: l'esito di ognuna finisce nel report della run.

Codice derivato da fetch_traffic_whitelist.py (A/B test di ottobre 2026), con due
differenze: ogni PDF conserva il proprio URL (citabile come fonte dell'evento) e
l'anno corrente è un parametro, così la selezione dei PDF è testabile.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from pipeline.sources import SOURCES, operator_for_url

HTTP_TIMEOUT = 30
MAX_TEXT_CHARS = 20_000
MAX_PDF_BYTES = 12 * 1024 * 1024
MAX_TOTAL_PDF_BYTES = 24 * 1024 * 1024
MAX_PDFS = 6
MAX_PDFS_PER_SOURCE = 2
TRUNCATION_MARK = "\n[... testo troncato ...]"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
)
ACCEPT_HTML = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
ACCEPT_PDF = "application/pdf,*/*;q=0.8"
ACCEPT_IMAGE = "image/webp,image/png,image/jpeg,*/*;q=0.8"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
NETWORK_ERRORS = (HTTPError, URLError, OSError, ValueError)


@dataclass(frozen=True)
class Document:
    source_key: str
    label: str
    url: str
    kind: Literal["html", "pdf", "image"]
    text: str = ""
    data: bytes = b""
    mime_type: str = ""


@dataclass
class SourceReport:
    key: str
    url: str
    ok: bool = False
    text_chars: int = 0
    pdf_count: int = 0
    notes: list[str] = field(default_factory=list)


@dataclass
class Corpus:
    documents: list[Document]
    reports: list[SourceReport]

    @property
    def urls(self) -> list[str]:
        return [d.url for d in self.documents]

    @property
    def is_empty(self) -> bool:
        return not self.documents


# --------------------------------------------------------------------------
# Rete
# --------------------------------------------------------------------------


def fetch_bytes(url: str, *, accept: str = ACCEPT_HTML, max_bytes: int = MAX_PDF_BYTES):
    """Ritorna (bytes, content_type, final_url, troncato)."""
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Language": "it-IT,it;q=0.9,fr-FR;q=0.8,fr;q=0.8,en;q=0.6",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    with urlopen(request, timeout=HTTP_TIMEOUT) as response:
        raw = response.read(max_bytes + 1)
        content_type = response.headers.get("Content-Type", "") or ""
        final_url = response.geturl() or url
    truncated = len(raw) > max_bytes
    return raw[:max_bytes], content_type, final_url, truncated


def decode_html(raw: bytes, content_type: str) -> str:
    match = re.search(r"charset=([\w\-]+)", content_type, re.IGNORECASE)
    for candidate in ((match.group(1) if match else ""), "utf-8", "latin-1"):
        if not candidate:
            continue
        try:
            return raw.decode(candidate)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


# --------------------------------------------------------------------------
# HTML -> testo e link
# --------------------------------------------------------------------------


class _TextExtractor(HTMLParser):
    _SKIP = {
        "script", "style", "noscript", "template", "svg", "nav", "header",
        "footer", "form", "iframe", "canvas", "aside",
    }
    _BREAK = {
        "p", "div", "br", "li", "ul", "ol", "tr", "td", "th", "table", "section",
        "article", "main", "h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd",
        "blockquote", "pre", "hr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag in self._BREAK:
            self.chunks.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in self._BREAK and not self._skip_depth:
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in self._BREAK and not self._skip_depth:
            self.chunks.append("\n")

    def handle_data(self, data):
        if not self._skip_depth and data.strip():
            self.chunks.append(data)


class _LinkCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag != "a" or self._href is not None:
            return
        href = dict(attrs).get("href")
        if href:
            self._href, self._text = href, []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.anchors.append((self._href, " ".join("".join(self._text).split())))
            self._href, self._text = None, []


def _feed(parser: HTMLParser, markup: str) -> None:
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # HTML malformato: si tiene quanto raccolto
        pass


def html_to_text(markup: str) -> str:
    parser = _TextExtractor()
    _feed(parser, markup)
    lines: list[str] = []
    for line in "".join(parser.chunks).splitlines():
        collapsed = re.sub(r"[ \t   ]+", " ", line).strip()
        if collapsed and (not lines or lines[-1] != collapsed):
            lines.append(collapsed)
    return "\n".join(lines)


def html_links(markup: str) -> list[tuple[str, str]]:
    collector = _LinkCollector()
    _feed(collector, markup)
    return collector.anchors


def truncate_text(text: str, limit: int = MAX_TEXT_CHARS) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit].rstrip() + TRUNCATION_MARK, True


# --------------------------------------------------------------------------
# Selezione dei PDF del periodo
# --------------------------------------------------------------------------

_MONTHS = {
    "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "giugno": 6,
    "luglio": 7, "agosto": 8, "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12,
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "aout": 8, "septembre": 9, "octobre": 10, "decembre": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}


def _year(text: str) -> int:
    years = [int(y) for y in re.findall(r"(20\d{2})", text)]
    return max(years) if years else 0


def _recency(text: str) -> int:
    months = [n for token, n in _MONTHS.items() if token in text]
    months += [int(m.group(2)) for m in re.finditer(r"(20\d{2})[-_/](\d{1,2})", text)]
    return _year(text) * 100 + (min(max(months), 12) if months else 0)


def select_pdf_links(anchors, base_url, *, today: date, pattern=None, limit=MAX_PDFS_PER_SOURCE):
    """Ritorna (url scelti, note). Priorità: pattern della fonte, poi i più recenti.

    I PDF di anni passati si scartano, a meno che l'hub non offra solo quelli.
    """
    candidates, notes, seen = [], [], set()
    for href, label in anchors:
        href = (href or "").strip()
        if not href or href.lower().startswith(("javascript:", "mailto:", "#")):
            continue
        target = urljoin(base_url, href)
        parsed = urlparse(target)
        haystack = f"{parsed.path} {parsed.query} {label}".lower()
        if target in seen or ".pdf" not in haystack:
            continue
        seen.add(target)
        candidates.append(
            {
                "url": target,
                "year": _year(haystack),
                "score": _recency(haystack),
                "matches": bool(pattern and re.search(pattern, haystack)),
            }
        )

    fresh = [c for c in candidates if c["year"] >= today.year]
    if fresh:
        notes += [f"PDF di un anno precedente ignorato: {c['url']}" for c in candidates if c not in fresh]
        candidates = fresh

    candidates.sort(key=lambda c: (not c["matches"], -c["score"]))
    return [c["url"] for c in candidates[:limit]], notes


# --------------------------------------------------------------------------
# Raccolta
# --------------------------------------------------------------------------


def image_mime(data: bytes) -> str | None:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return None


_IMG_SRC = re.compile(r"<img\b[^>]*?\bsrc=[\"']([^\"']+)[\"']", re.IGNORECASE)


def main_image_url(markup: str, base_url: str) -> str | None:
    """Prima immagine del corpo dell'articolo (WordPress: 'entry-content')."""
    start = markup.find("entry-content")
    match = _IMG_SRC.search(markup, start if start >= 0 else 0)
    return urljoin(base_url, match.group(1)) if match else None


def ingest_image_post(source: dict, *, fetch=fetch_bytes) -> tuple[list[Document], SourceReport]:
    report = SourceReport(key=source["key"], url=source["url"])
    raw, content_type, final_url, _ = fetch(source["url"])
    posts = [
        (urljoin(final_url, href), label)
        for href, label in html_links(decode_html(raw, content_type))
        if re.search(source["post_pattern"], href, re.IGNORECASE)
    ]
    if not posts:
        report.notes.append("nessuna news corrispondente trovata nell'elenco")
        return [], report

    post_url, post_label = posts[0]  # l'elenco news è in ordine dal più recente
    raw, content_type, final_post_url, _ = fetch(post_url)
    image_url = main_image_url(decode_html(raw, content_type), final_post_url)
    if not image_url:
        report.notes.append(f"nessuna immagine nella news ({post_url})")
        return [], report

    data, _, _, truncated = fetch(image_url, accept=ACCEPT_IMAGE, max_bytes=MAX_IMAGE_BYTES)
    mime = image_mime(data)
    if truncated or not mime:
        report.notes.append(f"immagine non valida o troppo grande, scartata ({image_url})")
        return [], report

    report.notes.append(f"immagine acquisita {len(data) // 1024} kB dalla news: {post_label[:90]}")
    label = f"{source['label']} — {post_label[:120]}"
    document = Document(source["key"], label, post_url, "image", data=data, mime_type=mime)
    report.ok = True
    return [document], report


def ingest_source(source: dict, *, today: date, fetch=fetch_bytes) -> tuple[list[Document], SourceReport]:
    if source["kind"] == "image_post":
        return ingest_image_post(source, fetch=fetch)

    report = SourceReport(key=source["key"], url=source["url"])
    raw, content_type, final_url, truncated = fetch(source["url"])
    markup = decode_html(raw, content_type)
    if truncated:
        report.notes.append(f"HTML troncato a {MAX_PDF_BYTES} byte")

    text, cut = truncate_text(html_to_text(markup))
    if cut:
        report.notes.append(f"testo troncato a {MAX_TEXT_CHARS} caratteri")

    documents: list[Document] = []
    pdf_links: list[str] = []
    if source["kind"] == "pdf":
        pdf_links, link_notes = select_pdf_links(
            html_links(markup), final_url, today=today, pattern=source.get("pdf_pattern")
        )
        report.notes += link_notes

    for link in pdf_links:
        try:
            data, _, _, pdf_truncated = fetch(link, accept=ACCEPT_PDF)
        except NETWORK_ERRORS as err:
            report.notes.append(f"PDF non scaricato ({link}): {err}")
            continue
        if not data.lstrip()[:5].startswith(b"%PDF"):
            report.notes.append(f"risposta non PDF, scartata ({link})")
            continue
        if pdf_truncated:
            report.notes.append(f"PDF troncato a {MAX_PDF_BYTES} byte ({link})")
        # Il PDF è citabile solo se sta su un dominio in whitelist; altrimenti
        # (es. CDN esterna) la fonte dichiarata resta la pagina hub del gestore.
        url = link if operator_for_url(link) else source["url"]
        documents.append(Document(source["key"], source["label"], url, "pdf", data=data))

    # Il testo della pagina serve sempre per le fonti HTML; per gli hub solo se
    # non è stato acquisito alcun PDF.
    if text.strip() and (source["kind"] == "html" or not documents):
        if source["kind"] == "pdf":
            report.notes.append("nessun PDF acquisito, uso il testo dell'hub")
        documents.insert(0, Document(source["key"], source["label"], source["url"], "html", text=text))

    report.ok = bool(documents)
    report.text_chars = sum(len(d.text) for d in documents)
    report.pdf_count = sum(1 for d in documents if d.kind == "pdf")
    return documents, report


def ingest_all(*, today: date, sources=SOURCES, fetch=fetch_bytes, log=print) -> Corpus:
    documents: list[Document] = []
    reports: list[SourceReport] = []
    pdf_total = 0

    for source in sources:
        log(f"📥 {source['label']}")
        try:
            docs, report = ingest_source(source, today=today, fetch=fetch)
        except Exception as err:  # rete o parsing imprevisti: si prosegue con le altre
            report = SourceReport(key=source["key"], url=source["url"])
            report.notes.append(f"fonte non disponibile: {type(err).__name__}: {err}")
            docs = []

        for doc in docs:
            if doc.kind == "pdf":
                if sum(1 for d in documents if d.kind == "pdf") >= MAX_PDFS:
                    report.notes.append(f"limite di {MAX_PDFS} PDF raggiunto, documento ignorato")
                    continue
                if pdf_total + len(doc.data) > MAX_TOTAL_PDF_BYTES:
                    report.notes.append("limite totale byte PDF raggiunto, documento ignorato")
                    continue
                pdf_total += len(doc.data)
            documents.append(doc)

        for note in report.notes:
            log(f"   · {note}")
        images = sum(1 for d in docs if d.kind == "image")
        extra = f", {images} immagine" if images else ""
        log(f"   {'✓' if report.ok else '⚠️'} {report.text_chars} caratteri, {report.pdf_count} PDF{extra}")
        reports.append(report)

    return Corpus(documents=documents, reports=reports)
