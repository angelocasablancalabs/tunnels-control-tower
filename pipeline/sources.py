"""Registro dei gestori ufficiali ammessi come fonte (whitelist).

Un evento è accettato solo se la sua fonte appartiene a uno di questi domini
(o a un loro sottodominio). La raccolta delle pagine (fase 2) estenderà questo
modulo con gli URL esatti da ispezionare.
"""

from urllib.parse import urlparse

# dominio registrato -> nome del gestore mostrato in UI
OFFICIAL_OPERATORS = {
    "sftrf.fr": "SFTRF",
    "sitaf.it": "SITAF",
    "tunnelmb.net": "TMB-GEIE",
    "atmb.com": "ATMB",
    "sav-a5.it": "SAV A5",
}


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
