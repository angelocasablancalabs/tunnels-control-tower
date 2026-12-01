"""Calcolo deterministico: lista di eventi validati -> snapshot per giorno.

Regole di business (unico punto in cui sono definite):

- Finestra: oggi (ora di Roma) + i 9 giorni successivi.
- Stato del giorno per corridoio = impatto massimo tra gli eventi "agganciati" al
  giorno. Un evento si aggancia al giorno in cui inizia; se dura più di 24 ore si
  aggancia anche a ogni altro giorno che tocca (cantieri, sensi unici di più giorni).
- La coda di una chiusura notturna (es. 23:00-06:00) NON cambia lo stato del giorno
  dopo, ma colora comunque le sue prime ore nella timeline: stesso comportamento
  della UI v1 con il "prevDay".
- Timeline (segments): una fascia per senso di marcia (IT_FR, FR_IT); un evento in
  entrambe le direzioni colora entrambi i binari. Svincoli chiusi, cantieri e stop
  tecnici sotto i 45 minuti restano solo nel testo.
- Titoli, durate e orari sono formattati qui, non dal modello linguistico.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from pipeline.models import (
    IMPACT_RANK,
    ROME,
    Corridor,
    CorridorDay,
    Day,
    Direction,
    Event,
    HgvDetour,
    Impact,
    Kind,
    QuickStatus,
    Segment,
    Snapshot,
    to_rome,
)

WINDOW_DAYS = 10
MINUTES_PER_DAY = 1440
MULTI_DAY = timedelta(hours=24)
# Stop tecnici: dai 45 minuti in su (inclusi) compaiono sul binario, sotto solo nel testo.
MICRO_STOP_MIN_ON_TIMELINE = timedelta(minutes=45)

DAY_NAMES_IT = ("Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica")

DIRECTION_IT = {
    Direction.IT_FR: "direzione Italia → Francia",
    Direction.FR_IT: "direzione Francia → Italia",
    Direction.ENTRAMBE: "entrambe le direzioni",
}

NO_BLOCK_TEXT = "Nessun blocco totale nei prossimi {n} giorni"


# --------------------------------------------------------------------------
# Tempo
# --------------------------------------------------------------------------


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0), ROME)
    end = datetime.combine(day + timedelta(days=1), time(0), ROME)
    return start, end


def overlaps(event: Event, day: date) -> bool:
    day_start, day_end = day_bounds(day)
    return event.start < day_end and event.end > day_start


def attaches_to(event: Event, day: date) -> bool:
    if event.start.date() == day:
        return True
    return event.end - event.start > MULTI_DAY and overlaps(event, day)


def _wall_minutes(moment: datetime) -> int:
    """Minuti da mezzanotte secondo l'orologio locale (corretto anche nei giorni DST)."""
    return moment.hour * 60 + moment.minute


def clip_to_day(event: Event, day: date) -> tuple[int, int] | None:
    day_start, day_end = day_bounds(day)
    start = max(event.start, day_start)
    end = min(event.end, day_end)
    if end <= start:
        return None
    start_min = 0 if start == day_start else _wall_minutes(start)
    end_min = MINUTES_PER_DAY if end == day_end else _wall_minutes(end)
    if end_min <= start_min:
        return None
    return start_min, end_min


# --------------------------------------------------------------------------
# Formattazione italiana
# --------------------------------------------------------------------------


def format_duration(delta: timedelta) -> str:
    total = int(delta.total_seconds() // 60)
    days, rest = divmod(total, MINUTES_PER_DAY)
    hours, minutes = divmod(rest, 60)
    if days:
        parts = ["1 giorno" if days == 1 else f"{days} giorni"]
        if hours:
            parts.append("1 ora" if hours == 1 else f"{hours} ore")
        return f"(durata: {' e '.join(parts)})"
    if hours and minutes:
        return f"(durata: {'1 ora' if hours == 1 else f'{hours} ore'} e {minutes} min)"
    if hours:
        return f"(durata: {'1 ora' if hours == 1 else f'{hours} ore'})"
    return f"(durata: {minutes} min)"


def format_range(event: Event) -> str:
    """'23:00-06:00' entro 24 ore; altrimenti 'dal 28/11 08:00 al 02/12 18:00'."""
    if event.end - event.start <= MULTI_DAY:
        return f"{event.start:%H:%M}-{event.end:%H:%M}"
    return f"dal {event.start:%d/%m %H:%M} al {event.end:%d/%m %H:%M}"


def format_delay(event: Event) -> str:
    if event.delay_min is None:
        return ""
    if event.delay_max is None or event.delay_max == event.delay_min:
        return f"+{event.delay_min} min"
    return f"+{event.delay_min}/{event.delay_max} min"


def format_title(event: Event) -> str:
    return f"{event.description} {format_range(event)} {format_duration(event.end - event.start)}"


def format_details(event: Event) -> str:
    parts = [f"{event.location}, {DIRECTION_IT[event.direction]}"]
    if event.kind is Kind.CHIUSURA_SVINCOLO:
        parts.append("chiuso solo lo svincolo: il transito sul corridoio prosegue")
    if event.hgv_detour is HgvDetour.NON_INDICATA:
        road = f" su {event.detour_road}" if event.detour_road else ""
        parts.append(
            f"deviazione{road} senza indicazioni per i mezzi pesanti: "
            "praticabilità per i 40-44t da verificare"
        )
    elif event.hgv_detour is HgvDetour.APERTA:
        detour = f"deviazione su {event.detour_road} aperta ai mezzi pesanti 40-44t"
        delay = format_delay(event)
        parts.append(f"{detour} ({delay})" if delay else detour)
    elif event.hgv_detour is HgvDetour.VIETATA:
        road = f" su {event.detour_road}" if event.detour_road else ""
        parts.append(f"deviazione{road} vietata ai mezzi pesanti 40-44t")
    elif event.hgv_detour is HgvDetour.ASSENTE:
        parts.append("nessun itinerario alternativo per i mezzi pesanti 40-44t")
    elif format_delay(event):
        parts.append(f"ritardo stimato {format_delay(event)}")
    parts.append(f"fonte {event.source.operator}")
    return "; ".join(parts) + "."


def format_micro_stop(event: Event) -> str:
    return f"Stop tecnico {format_range(event)} ({DIRECTION_IT[event.direction]})"


# --------------------------------------------------------------------------
# Calcolo
# --------------------------------------------------------------------------


def _severity_key(event: Event) -> tuple[int, datetime]:
    return (-IMPACT_RANK[event.impact], event.start)


def _segment_type(event: Event) -> str | None:
    """Colore dell'evento sul binario; None = solo nel testo, binario invariato.

    - svincolo chiuso: il transito sul corridoio prosegue -> solo testo;
    - cantiere (riduzione di corsia, scambio di carreggiata): il 40-44t passa quasi
      senza impatto -> solo testo (owner, 2026-12-01; da rivalutare per cantieri con code);
    - stop tecnico sotto i 45 minuti -> solo testo;
    - deviazione non indicata dalla fonte -> 'unverified' (da verificare).
    """
    if event.impact is Impact.BLOCCO_TOTALE:
        return "closed"
    if event.kind in (Kind.CHIUSURA_SVINCOLO, Kind.CANTIERE):
        return None
    if event.kind is Kind.MICRO_STOP:
        return "micro" if event.end - event.start >= MICRO_STOP_MIN_ON_TIMELINE else None
    if event.hgv_detour is HgvDetour.NON_INDICATA:
        return "unverified"
    return "restricted"


def _segment_directions(event: Event) -> tuple[str, ...]:
    if event.direction is Direction.ENTRAMBE:
        return (Direction.IT_FR.value, Direction.FR_IT.value)
    return (event.direction.value,)


def _merge_segments(raw: list[Segment]) -> list[Segment]:
    """Unisce le fasce sovrapposte o contigue dello stesso senso e dello stesso tipo."""
    merged: list[Segment] = []
    for seg in sorted(raw, key=lambda s: (s.direction, s.type, s.start_min, s.end_min)):
        last = merged[-1] if merged else None
        if (
            last
            and last.direction == seg.direction
            and last.type == seg.type
            and seg.start_min <= last.end_min
        ):
            merged[-1] = Segment(
                direction=seg.direction,
                start_min=last.start_min,
                end_min=max(last.end_min, seg.end_min),
                type=seg.type,
            )
        else:
            merged.append(seg)
    return sorted(merged, key=lambda s: (s.direction, s.start_min, s.end_min, s.type))


def build_corridor_day(events: list[Event], day: date) -> CorridorDay:
    attached = sorted((e for e in events if attaches_to(e, day)), key=_severity_key)

    segments = []
    for event in events:
        seg_type = _segment_type(event)
        window = clip_to_day(event, day)
        if seg_type and window:
            segments.extend(
                Segment(direction=d, start_min=window[0], end_min=window[1], type=seg_type)
                for d in _segment_directions(event)
            )

    if not attached:
        return CorridorDay(
            status=Impact.REGOLARE,
            title="Transito Regolare",
            details="",
            micro_stops="",
            event_ids=[],
            segments=_merge_segments(segments),
        )

    main = attached[0]
    others = [e for e in attached if e.kind is not Kind.MICRO_STOP or e is main]
    micro = sorted((e for e in attached if e.kind is Kind.MICRO_STOP), key=lambda e: e.start)

    return CorridorDay(
        status=main.impact,
        title=format_title(main),
        details=" · ".join(format_details(e) for e in others),
        micro_stops="; ".join(format_micro_stop(e) for e in micro),
        event_ids=[e.id for e in attached],
        segments=_merge_segments(segments),
    )


def next_block_text(events: list[Event], now: datetime, window_days: int) -> str:
    upcoming = sorted(
        (e for e in events if e.impact is Impact.BLOCCO_TOTALE and e.end > now),
        key=lambda e: e.start,
    )
    if not upcoming:
        return NO_BLOCK_TEXT.format(n=window_days)
    event = upcoming[0]
    return f"{event.start:%d/%m}: {format_title(event)}"


def build_snapshot(
    events: list[Event],
    generated_at: datetime,
    window_days: int = WINDOW_DAYS,
) -> Snapshot:
    now = to_rome(generated_at)
    today = now.date()
    days = [today + timedelta(days=i) for i in range(window_days)]
    window_start, _ = day_bounds(days[0])
    _, window_end = day_bounds(days[-1])

    unique = {e.id: e for e in events if e.start < window_end and e.end > window_start}
    in_window = sorted(unique.values(), key=lambda e: (e.start, e.corridor, e.id))
    by_corridor = {c: [e for e in in_window if e.corridor is c] for c in Corridor}

    return Snapshot(
        last_updated=f"{now:%Y-%m-%d %H:%M}",
        generated_at=now,
        window_start=today,
        window_days=window_days,
        quick_status=QuickStatus(
            frejus_next_block=next_block_text(by_corridor[Corridor.FREJUS], now, window_days),
            monte_bianco_next_block=next_block_text(
                by_corridor[Corridor.MONTE_BIANCO], now, window_days
            ),
        ),
        events=in_window,
        days=[
            Day(
                date=d,
                day_name=DAY_NAMES_IT[d.weekday()],
                is_today=d == today,
                frejus=build_corridor_day(by_corridor[Corridor.FREJUS], d),
                monte_bianco=build_corridor_day(by_corridor[Corridor.MONTE_BIANCO], d),
            )
            for d in days
        ],
    )
