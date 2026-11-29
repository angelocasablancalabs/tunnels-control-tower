from datetime import date
from urllib.error import URLError

from pipeline.ingest import html_to_text, ingest_all, ingest_source, select_pdf_links

TODAY = date(2026, 11, 29)
PDF = b"%PDF-1.7 contenuto di prova"


def test_html_to_text_drops_chrome_and_keeps_lines():
    markup = """<html><head><script>var x=1</script><style>p{}</style></head>
    <body><nav>Menu</nav><main><h1>Fermetures</h1><p>Nuit du 30&nbsp;novembre :
    fermeture   22h-6h</p><p>Nuit du 30&nbsp;novembre : fermeture 22h-6h</p></main>
    <footer>Contatti</footer></body></html>"""
    assert html_to_text(markup) == "Fermetures\nNuit du 30 novembre :\nfermeture 22h-6h\nNuit du 30 novembre : fermeture 22h-6h"


def test_select_pdf_links_prefers_pattern_and_current_year():
    anchors = [
        ("/docs/programma-chiusure-2025-12.pdf", "Dicembre 2025"),
        ("/docs/notizia-2026.pdf", "Comunicato"),
        ("/docs/programma-chiusure-2026-11.pdf", "Novembre 2026"),
        ("/docs/programma-chiusure-2026-12.pdf", "Dicembre 2026"),
        ("mailto:info@example.com", "mail"),
        ("/pagina.html", "non pdf"),
    ]
    links, notes = select_pdf_links(
        anchors, "https://www.sitaf.it/chiusure/", today=TODAY, pattern=r"programma[-_ ]?chiusure"
    )
    assert links == [
        "https://www.sitaf.it/docs/programma-chiusure-2026-12.pdf",
        "https://www.sitaf.it/docs/programma-chiusure-2026-11.pdf",
    ]
    assert notes == ["PDF di un anno precedente ignorato: https://www.sitaf.it/docs/programma-chiusure-2025-12.pdf"]


def test_select_pdf_links_keeps_old_pdfs_when_hub_has_only_those():
    links, _ = select_pdf_links([("/a-2025.pdf", "")], "https://www.sitaf.it/", today=TODAY)
    assert links == ["https://www.sitaf.it/a-2025.pdf"]


def _fake_fetch(pages):
    def fetch(url, accept=None, max_bytes=None):
        if url not in pages:
            raise URLError("irraggiungibile")
        body = pages[url]
        kind = "application/pdf" if body.startswith(b"%PDF") else "text/html; charset=utf-8"
        return body, kind, url, False
    return fetch


HUB = {"key": "sitaf_t4", "corridor": "frejus", "label": "SITAF", "url": "https://www.sitaf.it/chiusure/", "kind": "pdf"}


def test_pdf_hub_keeps_each_pdf_url_and_falls_back_to_hub_for_external_hosts():
    fetch = _fake_fetch({
        HUB["url"]: b'<a href="/f/chiusure-2026-12.pdf">x</a><a href="https://cdn.example.net/chiusure-2026-11.pdf">y</a>',
        "https://www.sitaf.it/f/chiusure-2026-12.pdf": PDF,
        "https://cdn.example.net/chiusure-2026-11.pdf": PDF,
    })
    docs, report = ingest_source(HUB, today=TODAY, fetch=fetch)
    assert [(d.kind, d.url) for d in docs] == [
        ("pdf", "https://www.sitaf.it/f/chiusure-2026-12.pdf"),
        ("pdf", HUB["url"]),
    ]
    assert report.ok and report.pdf_count == 2


def test_pdf_hub_without_pdfs_uses_hub_text():
    fetch = _fake_fetch({HUB["url"]: b"<p>Nessuna chiusura programmata nel mese</p>"})
    docs, report = ingest_source(HUB, today=TODAY, fetch=fetch)
    assert [(d.kind, d.text) for d in docs] == [("html", "Nessuna chiusura programmata nel mese")]
    assert "nessun PDF acquisito, uso il testo dell'hub" in report.notes


def test_non_pdf_payload_is_discarded():
    fetch = _fake_fetch({
        HUB["url"]: b'<p>Hub</p><a href="/x-2026.pdf">x</a>',
        "https://www.sitaf.it/x-2026.pdf": b"<html>errore</html>",
    })
    docs, report = ingest_source(HUB, today=TODAY, fetch=fetch)
    assert [d.kind for d in docs] == ["html"]
    assert any("risposta non PDF" in n for n in report.notes)


def test_ingest_all_survives_a_failing_source():
    sources = [
        {"key": "ok", "corridor": "frejus", "label": "OK", "url": "https://www.sftrf.fr/a", "kind": "html"},
        {"key": "ko", "corridor": "monte_bianco", "label": "KO", "url": "https://www.atmb.com/b", "kind": "html"},
    ]
    corpus = ingest_all(
        today=TODAY, sources=sources, fetch=_fake_fetch({"https://www.sftrf.fr/a": b"<p>Fermeture</p>"}), log=lambda *_: None
    )
    assert [r.ok for r in corpus.reports] == [True, False]
    assert "fonte non disponibile" in corpus.reports[1].notes[0]
    assert corpus.urls == ["https://www.sftrf.fr/a"]


# --- fonte "immagine in una news" (RAV) -------------------------------------

WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 contenuto"
RAV = {
    "key": "rav_a5", "corridor": "monte_bianco", "label": "RAV",
    "url": "https://www.ravspa.it/news", "kind": "image_post", "post_pattern": r"pianificazione-dei-cantieri",
}
NEWS = (
    b'<a href="/news/altro">Altro</a>'
    b'<a href="/news/pianificazione-dei-cantieri-aggiornamento-del-26-11-2026">27 Novembre Pianificazione</a>'
    b'<a href="/news/pianificazione-dei-cantieri-aggiornamento-del-19-11-2026">20 Novembre Pianificazione</a>'
)
POST = (
    b'<header><img src="/logo.png"></header><div class="entry-content">'
    b'<figure><img decoding="async" width="2560" src="https://www.ravspa.it/up/piano.webp" srcset="x 300w"></figure></div>'
)
POST_URL = "https://www.ravspa.it/news/pianificazione-dei-cantieri-aggiornamento-del-26-11-2026"


def test_image_post_takes_latest_post_and_its_main_image():
    fetch = _fake_fetch({RAV["url"]: NEWS, POST_URL: POST, "https://www.ravspa.it/up/piano.webp": WEBP})
    docs, report = ingest_source(RAV, today=TODAY, fetch=fetch)
    assert [(d.kind, d.url, d.mime_type) for d in docs] == [("image", POST_URL, "image/webp")]
    assert docs[0].data == WEBP
    assert "27 Novembre Pianificazione" in docs[0].label
    assert report.ok


def test_image_post_without_matching_post_or_with_bad_image():
    docs, report = ingest_source(RAV, today=TODAY, fetch=_fake_fetch({RAV["url"]: b"<a href='/news/x'>x</a>"}))
    assert docs == [] and not report.ok

    fetch = _fake_fetch({RAV["url"]: NEWS, POST_URL: POST, "https://www.ravspa.it/up/piano.webp": b"<html>404</html>"})
    docs, report = ingest_source(RAV, today=TODAY, fetch=fetch)
    assert docs == [] and any("immagine non valida" in n for n in report.notes)
