"""Registro dei gestori ufficiali ammessi come fonte (whitelist).

Un evento è accettato solo se la sua fonte appartiene a uno di questi domini
(o a un loro sottodominio). SOURCES elenca le pagine esatte da ispezionare:
  kind="html"       -> si usa il testo della pagina
  kind="pdf"        -> la pagina è un hub: si scaricano i PDF del periodo
  kind="image_post" -> la pagina è un elenco news: si apre la news più recente che
                       rispetta post_pattern e se ne scarica l'immagine principale
"""

from urllib.parse import urlparse

# dominio registrato -> nome del gestore mostrato in UI
OFFICIAL_OPERATORS = {
    "sftrf.fr": "SFTRF",
    "sitaf.it": "SITAF",
    "tunnelmb.net": "TMB-GEIE",
    "atmb.com": "ATMB",
    "sav-a5.it": "SAV A5",
    "ravspa.it": "RAV",
}

SOURCES = [
    {
        "key": "sftrf_t4",
        "corridor": "frejus",
        "label": "SFTRF — Traforo del Fréjus (T4): alternat e fermetures",
        "url": "https://www.sftrf.fr/le-tunnel/alternat-et-fermetures/",
        "kind": "html",
    },
    {
        "key": "sftrf_a43",
        "corridor": "frejus",
        "label": "SFTRF — A43 Maurienne: travaux et fermetures",
        "url": "https://www.sftrf.fr/autoroute/travaux-et-fermetures/",
        "kind": "html",
    },
    {
        "key": "sitaf_t4",
        "corridor": "frejus",
        "label": "SITAF — T4 Fréjus: chiusure programmate (PDF mensile)",
        "url": "https://www.sitaf.it/chiusure-programmate/",
        "kind": "pdf",
        "pdf_pattern": r"programma[-_ ]?chiusure[^/]*\.pdf",
    },
    {
        "key": "sitaf_a32",
        "corridor": "frejus",
        "label": "SITAF — A32 Autostrada: chiusure programmate (PDF mensile)",
        "url": "https://www.sitaf.it/chiusure-programmate-a32/",
        "kind": "pdf",
        "pdf_pattern": r"(?:aggiornamento[-_ ]?)?chiusure[^/]*\.pdf",
    },
    {
        "key": "tmb_geie",
        "corridor": "monte_bianco",
        "label": "TMB-GEIE — Monte Bianco: interruzioni e previsioni (PDF)",
        "url": "https://www.tunnelmb.net/it-IT/interruzioni-e-previsioni",
        "kind": "pdf",
        "pdf_pattern": r"(?:chiusur|programmat|calendario)[^/]*\.pdf",
    },
    {
        "key": "atmb",
        "corridor": "monte_bianco",
        "label": "ATMB — A40 / RN205: calendario notti di chiusura",
        "url": (
            "https://www.atmb.com/info-trafic-a40-rn205/"
            "calendrier-des-nuits-de-fermeture-sur-la40-et-la-rn205/"
        ),
        "kind": "html",
    },
    {
        "key": "sav_a5",
        "corridor": "monte_bianco",
        "label": "SAV — A5: chiusure programmate",
        "url": "https://www.sav-a5.it/chiusure-programmate/",
        "kind": "html",
    },
    {
        # RAV pubblica il piano cantieri come immagine (tabella) dentro una news
        # aggiornata periodicamente: si apre la news più recente e se ne prende l'immagine.
        "key": "rav_a5",
        "corridor": "monte_bianco",
        "label": "RAV — A5 Aosta-Courmayeur: pianificazione cantieri (immagine)",
        "url": "https://www.ravspa.it/news",
        "kind": "image_post",
        "post_pattern": r"pianificazione-dei-cantieri",
    },
]


def operator_for_url(url):
    """Ritorna il gestore ufficiale dell'URL, oppure None se fuori whitelist."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return None
    host = (parsed.hostname or "").lower()
    for domain, operator in OFFICIAL_OPERATORS.items():
        if host == domain or host.endswith("." + domain):
            return operator
    return None
