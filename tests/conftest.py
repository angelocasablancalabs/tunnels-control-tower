"""Fabbrica di eventi per i test. Dati di prova: non sono informazioni di traffico reali."""

from datetime import datetime

import pytest

from pipeline.models import Event

FIXTURE_QUOTE = "Testo di prova per i test automatici, non è un comunicato reale."


def _event(**overrides):
    payload = {
        "corridor": "frejus",
        "location": "Traforo T4",
        "direction": "ENTRAMBE",
        "kind": "CHIUSURA",
        "start": datetime(2026, 11, 30, 23, 0),
        "end": datetime(2026, 12, 1, 6, 0),
        "hgv_detour": "ASSENTE",
        "description": "Chiusura totale notturna Traforo T4",
        "source": {"url": "https://www.sftrf.fr/le-tunnel/alternat-et-fermetures/", "quote": FIXTURE_QUOTE},
    }
    payload.update(overrides)
    return Event.model_validate(payload)


@pytest.fixture
def make_event():
    return _event
