from datetime import date, datetime, timedelta

import pytest

from pipeline.derive import (
    build_corridor_day,
    build_snapshot,
    clip_to_day,
    format_duration,
    format_range,
)
from pipeline.models import Impact, Segment

NOW = datetime(2026, 11, 29, 9, 15)  # domenica mattina, ora di Roma


def seg(start_h, start_m, end_h, end_m, kind, direction):
    return Segment(
        direction=direction, start_min=start_h * 60 + start_m, end_min=end_h * 60 + end_m, type=kind
    )


def both(*specs):
    """Fasce di un evento in entrambe le direzioni: stesso disegno sui due binari."""
    return [seg(*spec, d) for d in ("FR_IT", "IT_FR") for spec in specs]


# --- chiusura notturna: il caso più frequente ------------------------------


def test_night_closure_blocks_start_day_and_colours_next_morning(make_event):
    night = make_event()  # 30/11 23:00 -> 01/12 06:00, nessun itinerario PL

    monday = build_corridor_day([night], date(2026, 11, 30))
    assert monday.status is Impact.BLOCCO_TOTALE
    assert monday.segments == both((23, 0, 24, 0, "closed"))
    assert monday.title == "Chiusura totale notturna Traforo T4 23:00-06:00 (durata: 7 ore)"
    assert monday.event_ids == [night.id]

    tuesday = build_corridor_day([night], date(2026, 12, 1))
    assert tuesday.status is Impact.REGOLARE  # la coda non cambia lo stato
    assert tuesday.title == "Transito Regolare"
    assert tuesday.segments == both((0, 0, 6, 0, "closed"))


def test_repeated_nights_are_separate_events(make_event):
    nights = [
        make_event(
            start=datetime(2026, 11, 30, 23, 0) + timedelta(days=i),
            end=datetime(2026, 12, 1, 6, 0) + timedelta(days=i),
        )
        for i in range(4)
    ]
    snap = build_snapshot(nights, NOW)
    by_date = {d.date: d.frejus for d in snap.days}

    for i in range(4):
        assert by_date[date(2026, 11, 30) + timedelta(days=i)].status is Impact.BLOCCO_TOTALE
    assert by_date[date(2026, 12, 4)].status is Impact.REGOLARE
    assert by_date[date(2026, 12, 4)].segments == both((0, 0, 6, 0, "closed"))
    assert by_date[date(2026, 12, 2)].segments == both((0, 0, 6, 0, "closed"), (23, 0, 24, 0, "closed"))


# --- restrizioni, micro-stop, precedenza -----------------------------------


def test_closure_with_open_detour_is_restriction_with_detour_details(make_event):
    event = make_event(
        location="A43 galleria Orelle",
        start=datetime(2026, 12, 2, 21, 0),
        end=datetime(2026, 12, 3, 6, 0),
        hgv_detour="APERTA",
        detour_road="RD 1006",
        delay_min=45,
        delay_max=60,
        description="Chiusura notturna A43 galleria Orelle",
    )
    day = build_corridor_day([event], date(2026, 12, 2))
    assert day.status is Impact.RESTRIZIONE
    assert day.segments == both((21, 0, 24, 0, "restricted"))
    assert "RD 1006 aperta ai mezzi pesanti 40-44t (+45/60 min)" in day.details
    assert day.details.endswith("fonte SFTRF.")


def test_micro_stops_feed_legacy_field_and_timeline(make_event):
    stops = [
        make_event(
            kind="MICRO_STOP",
            direction="FR_IT",
            start=datetime(2026, 11, 29, h, m),
            end=datetime(2026, 11, 29, h2, m2),
            description="Stop tecnico posa cantiere Tube 1",
        )
        for h, m, h2, m2 in ((4, 30, 5, 15), (22, 30, 23, 15))
    ]
    day = build_corridor_day(stops, date(2026, 11, 29))
    assert day.status is Impact.RESTRIZIONE
    assert day.micro_stops == (
        "Stop tecnico 04:30-05:15 (direzione Francia → Italia); "
        "Stop tecnico 22:30-23:15 (direzione Francia → Italia)"
    )
    assert day.segments == [seg(4, 30, 5, 15, "micro", "FR_IT"), seg(22, 30, 23, 15, "micro", "FR_IT")]


def test_block_wins_over_restriction_for_status_and_title(make_event):
    restriction = make_event(
        kind="SENSO_UNICO_ALTERNATO",
        hgv_detour="NON_APPLICABILE",
        start=datetime(2026, 11, 30, 8, 0),
        end=datetime(2026, 11, 30, 12, 0),
        description="Senso unico alternato T4",
    )
    block = make_event()
    day = build_corridor_day([restriction, block], date(2026, 11, 30))
    assert day.status is Impact.BLOCCO_TOTALE
    assert day.title.startswith("Chiusura totale notturna")
    assert day.event_ids == [block.id, restriction.id]
    assert len(day.details.split(" · ")) == 2


def test_overlapping_segments_of_same_type_are_merged(make_event):
    a = make_event(start=datetime(2026, 11, 30, 21, 0), end=datetime(2026, 11, 30, 23, 30))
    b = make_event(location="A43 Charmaix", start=datetime(2026, 11, 30, 23, 0), end=datetime(2026, 12, 1, 6, 0))
    day = build_corridor_day([a, b], date(2026, 11, 30))
    assert day.segments == both((21, 0, 24, 0, "closed"))


# --- eventi di più giorni ---------------------------------------------------


def test_multi_day_event_attaches_to_every_day_it_touches(make_event):
    works = make_event(
        location="A32 Susa-Oulx",
        kind="CANTIERE",
        hgv_detour="NON_APPLICABILE",
        start=datetime(2026, 11, 25, 8, 0),  # iniziato prima della finestra
        end=datetime(2026, 12, 2, 18, 0),
        description="Restringimento di carreggiata A32",
    )
    snap = build_snapshot([works], NOW)
    statuses = {d.date: d.frejus.status for d in snap.days}
    for d in (date(2026, 11, 29), date(2026, 12, 1), date(2026, 12, 2)):
        assert statuses[d] is Impact.RESTRIZIONE
    assert statuses[date(2026, 12, 3)] is Impact.REGOLARE
    assert "dal 25/11 08:00 al 02/12 18:00" in snap.days[0].frejus.title


# --- finestra e snapshot ----------------------------------------------------


def test_snapshot_window_today_and_filtering(make_event):
    outside = make_event(start=datetime(2026, 12, 20, 23, 0), end=datetime(2026, 12, 21, 6, 0))
    past = make_event(start=datetime(2026, 11, 20, 23, 0), end=datetime(2026, 11, 21, 6, 0))
    tail = make_event(start=datetime(2026, 11, 28, 23, 0), end=datetime(2026, 11, 29, 6, 0))
    snap = build_snapshot([outside, past, tail, make_event(), make_event()], NOW)

    assert snap.last_updated == "2026-11-29 09:15"
    assert [d.date for d in snap.days][0] == date(2026, 11, 29)
    assert len(snap.days) == 10
    assert [d.is_today for d in snap.days].count(True) == 1 and snap.days[0].is_today
    assert snap.days[0].day_name == "Domenica"
    assert {e.id for e in snap.events} == {tail.id, make_event().id}  # duplicato rimosso
    assert snap.days[0].frejus.status is Impact.REGOLARE
    assert snap.days[0].frejus.segments == both((0, 0, 6, 0, "closed"))


def test_quick_status(make_event):
    snap = build_snapshot([make_event()], NOW)
    assert snap.quick_status.frejus_next_block == (
        "30/11: Chiusura totale notturna Traforo T4 23:00-06:00 (durata: 7 ore)"
    )
    assert snap.quick_status.monte_bianco_next_block == "Nessun blocco totale nei prossimi 10 giorni"


def test_snapshot_json_keeps_v1_fields_read_by_the_ui(make_event):
    payload = build_snapshot([make_event()], NOW).model_dump(mode="json")
    assert payload["schema_version"] == 3
    assert {"last_updated", "quick_status", "days"} <= payload.keys()
    day = payload["days"][1]
    assert day["date"] == "2026-11-30"
    assert {"date", "day_name", "is_today", "frejus", "monte_bianco"} <= day.keys()
    assert {"status", "title", "details", "micro_stops"} <= day["frejus"].keys()
    assert day["frejus"]["status"] == "BLOCCO_TOTALE"


# --- tempo e formattazione --------------------------------------------------


@pytest.mark.parametrize(
    ("minutes", "text"),
    [
        (45, "(durata: 45 min)"),
        (60, "(durata: 1 ora)"),
        (420, "(durata: 7 ore)"),
        (90, "(durata: 1 ora e 30 min)"),
        (1440, "(durata: 1 giorno)"),
        (3 * 1440 + 120, "(durata: 3 giorni e 2 ore)"),
    ],
)
def test_format_duration(minutes, text):
    assert format_duration(timedelta(minutes=minutes)) == text


def test_format_range_for_short_and_long_events(make_event):
    assert format_range(make_event()) == "23:00-06:00"
    long = make_event(end=datetime(2026, 12, 3, 6, 0))
    assert format_range(long) == "dal 30/11 23:00 al 03/12 06:00"


@pytest.mark.parametrize(
    ("day", "start", "end", "expected"),
    [
        # 28/03/2027: ora legale, alle 02:00 si passa alle 03:00
        (date(2027, 3, 28), datetime(2027, 3, 28, 1, 0), datetime(2027, 3, 28, 4, 0), (60, 240)),
        # 31/10/2027: ritorno all'ora solare
        (date(2027, 10, 31), datetime(2027, 10, 30, 23, 0), datetime(2027, 10, 31, 6, 0), (0, 360)),
    ],
)
def test_clip_uses_wall_clock_on_dst_days(make_event, day, start, end, expected):
    assert clip_to_day(make_event(start=start, end=end), day) == expected


# --- deviazione non indicata e svincoli -------------------------------------


def test_unknown_detour_is_restriction_to_verify(make_event):
    event = make_event(
        corridor="monte_bianco",
        location="A40 Bonneville-Cluses",
        direction="FR_IT",
        start=datetime(2026, 11, 30, 21, 0),
        end=datetime(2026, 12, 1, 5, 0),
        hgv_detour="NON_INDICATA",
        description="Chiusura notturna A40 tra Bonneville e Cluses",
        source={"url": "https://www.atmb.com/calendrier", "quote": "Les déviations se feront par le réseau secondaire"},
    )
    day = build_corridor_day([event], date(2026, 11, 30))
    assert day.status is Impact.RESTRIZIONE
    assert day.segments == [seg(21, 0, 24, 0, "unverified", "FR_IT")]
    assert "praticabilità per i 40-44t da verificare" in day.details
    assert day.details.endswith("fonte ATMB.")


def test_interchange_closure_never_blocks(make_event):
    event = make_event(
        kind="CHIUSURA_SVINCOLO",
        location="A32 svincolo di Borgone",
        start=datetime(2026, 12, 2, 22, 30),
        end=datetime(2026, 12, 3, 6, 0),
        hgv_detour="NON_INDICATA",
        description="Chiusura svincolo di Borgone",
        source={"url": "https://www.sitaf.it/x.pdf", "quote": "svincolo di BORGONE entrambe 49 X 22:30 06:00"},
    )
    day = build_corridor_day([event], date(2026, 12, 2))
    assert day.status is Impact.RESTRIZIONE
    assert "chiuso solo lo svincolo: il transito sul corridoio prosegue" in day.details
    assert day.segments == []  # il transito prosegue: binario invariato, solo testo


# --- binari per senso di marcia ---------------------------------------------


def test_one_way_closure_colours_only_its_rail(make_event):
    event = make_event(
        location="A32 tratta Susa - Oulx ovest",
        direction="IT_FR",
        start=datetime(2026, 12, 3, 22, 30),
        end=datetime(2026, 12, 4, 5, 30),
        description="Chiusura notturna A32 Susa - Oulx ovest",
    )
    assert build_corridor_day([event], date(2026, 12, 3)).segments == [seg(22, 30, 24, 0, "closed", "IT_FR")]
    assert build_corridor_day([event], date(2026, 12, 4)).segments == [seg(0, 0, 5, 30, "closed", "IT_FR")]


def test_rails_are_merged_independently(make_event):
    tunnel = make_event(start=datetime(2026, 11, 30, 23, 0), end=datetime(2026, 12, 1, 6, 0))
    artery = make_event(
        location="A32 tratta Oulx - Susa est",
        direction="FR_IT",
        start=datetime(2026, 11, 30, 22, 0),
        end=datetime(2026, 12, 1, 5, 0),
        description="Chiusura notturna A32 Oulx - Susa est",
    )
    day = build_corridor_day([tunnel, artery], date(2026, 11, 30))
    assert day.segments == [seg(22, 0, 24, 0, "closed", "FR_IT"), seg(23, 0, 24, 0, "closed", "IT_FR")]


def test_micro_stop_under_45_minutes_stays_in_text_only(make_event):
    short = make_event(
        kind="MICRO_STOP",
        direction="FR_IT",
        start=datetime(2026, 11, 29, 4, 30),
        end=datetime(2026, 11, 29, 5, 14),
        description="Stop tecnico posa cantiere",
    )
    day = build_corridor_day([short], date(2026, 11, 29))
    assert day.segments == []
    assert day.micro_stops == "Stop tecnico 04:30-05:14 (direzione Francia → Italia)"


def test_works_stay_in_text_only_and_keep_restriction_status(make_event):
    works = make_event(
        corridor="monte_bianco",
        location="A5 Aosta - Monte Bianco",
        kind="CANTIERE",
        hgv_detour="NON_APPLICABILE",
        start=datetime(2026, 11, 30, 8, 0),
        end=datetime(2026, 11, 30, 18, 0),
        description="Cantiere con scambio di carreggiata",
        source={"url": "https://www.ravspa.it/news", "quote": "Testo di prova per i test automatici."},
    )
    day = build_corridor_day([works], date(2026, 11, 30))
    assert day.segments == []  # binario verde: il 40-44t passa, la nota resta nel testo
    assert day.status is Impact.RESTRIZIONE
    assert "A5 Aosta - Monte Bianco" in day.details


def test_alternating_one_way_stays_restricted_on_the_rail(make_event):
    one_way = make_event(
        kind="SENSO_UNICO_ALTERNATO",
        hgv_detour="NON_APPLICABILE",
        start=datetime(2026, 11, 30, 8, 0),
        end=datetime(2026, 11, 30, 12, 0),
        description="Senso unico alternato T4",
    )
    day = build_corridor_day([one_way], date(2026, 11, 30))
    assert day.segments == both((8, 0, 12, 0, "restricted"))
