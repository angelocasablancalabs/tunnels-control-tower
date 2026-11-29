from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from pipeline.models import ROME, HgvDetour, Impact, Kind, classify_impact
from pipeline.sources import operator_for_url


@pytest.mark.parametrize(
    ("kind", "detour", "expected"),
    [
        (Kind.CHIUSURA, HgvDetour.ASSENTE, Impact.BLOCCO_TOTALE),
        (Kind.CHIUSURA, HgvDetour.VIETATA, Impact.BLOCCO_TOTALE),
        (Kind.CHIUSURA, HgvDetour.APERTA, Impact.RESTRIZIONE),
        (Kind.CHIUSURA, HgvDetour.NON_INDICATA, Impact.RESTRIZIONE),
        (Kind.CHIUSURA_SVINCOLO, HgvDetour.ASSENTE, Impact.RESTRIZIONE),
        (Kind.CHIUSURA_SVINCOLO, HgvDetour.VIETATA, Impact.RESTRIZIONE),
        (Kind.MICRO_STOP, HgvDetour.ASSENTE, Impact.RESTRIZIONE),
        (Kind.SENSO_UNICO_ALTERNATO, HgvDetour.NON_APPLICABILE, Impact.RESTRIZIONE),
        (Kind.CANTIERE, HgvDetour.NON_APPLICABILE, Impact.RESTRIZIONE),
    ],
)
def test_classify_impact(kind, detour, expected):
    assert classify_impact(kind, detour) is expected


def test_naive_times_are_rome_and_aware_times_are_converted(make_event):
    naive = make_event()
    assert naive.start.tzinfo is ROME
    assert naive.start.hour == 23

    aware = make_event(start=datetime(2026, 11, 30, 22, 0, tzinfo=timezone.utc))
    assert aware.start.hour == 23  # UTC+1 in inverno


def test_end_must_follow_start(make_event):
    with pytest.raises(ValidationError, match="end deve essere successivo"):
        make_event(end=datetime(2026, 11, 30, 23, 0))


def test_closure_requires_detour_status(make_event):
    with pytest.raises(ValidationError, match="deviazione PL"):
        make_event(hgv_detour="NON_APPLICABILE")


def test_open_detour_requires_road(make_event):
    with pytest.raises(ValidationError, match="senza strada"):
        make_event(hgv_detour="APERTA")
    assert make_event(hgv_detour="APERTA", detour_road="RD 1006").impact is Impact.RESTRIZIONE


def test_delay_range_is_consistent(make_event):
    with pytest.raises(ValidationError, match="inferiore"):
        make_event(delay_min=60, delay_max=45)
    with pytest.raises(ValidationError, match="senza delay_min"):
        make_event(delay_max=45)


def test_unknown_fields_are_rejected(make_event):
    with pytest.raises(ValidationError):
        make_event(status="BLOCCO_TOTALE")


@pytest.mark.parametrize(
    ("url", "operator"),
    [
        ("https://www.sftrf.fr/autoroute/travaux-et-fermetures/", "SFTRF"),
        ("https://sitaf.it/chiusure-programmate/", "SITAF"),
        ("https://www.tunnelmb.net/it-IT/interruzioni-e-previsioni", "TMB-GEIE"),
        ("https://www.ravspa.it/news/pianificazione", "RAV"),
        ("https://evil-sftrf.fr/fake", None),
        ("https://sftrf.fr.example.com/", None),
        ("ftp://www.sitaf.it/file.pdf", None),
        ("https://www.bison-fute.gouv.fr/", None),
    ],
)
def test_whitelist(url, operator):
    assert operator_for_url(url) == operator


def test_source_outside_whitelist_is_rejected(make_event):
    with pytest.raises(ValidationError, match="fuori whitelist"):
        make_event(source={"url": "https://www.example.com/news", "quote": "x" * 20})


def test_source_quote_is_mandatory(make_event):
    with pytest.raises(ValidationError):
        make_event(source={"url": "https://www.sitaf.it/", "quote": ""})


def test_id_is_stable_and_discriminating(make_event):
    assert make_event().id == make_event().id
    assert make_event().id != make_event(direction="IT_FR").id
    assert len(make_event().id) == 12


def test_computed_fields_are_serialized(make_event):
    dumped = make_event().model_dump(mode="json")
    assert dumped["impact"] == "BLOCCO_TOTALE"
    assert dumped["source"]["operator"] == "SFTRF"
    assert dumped["start"] == "2026-11-30T23:00:00+01:00"
