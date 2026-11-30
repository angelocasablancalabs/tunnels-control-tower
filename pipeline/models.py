"""Modello dati v2: eventi strutturati estratti dalle fonti ufficiali.

Principio: il modello linguistico riporta solo FATTI (cosa succede, dove, quando,
se la deviazione è aperta ai mezzi pesanti, con quale citazione della fonte).
L'impatto per il dispatch (BLOCCO_TOTALE / RESTRIZIONE) è una regola di codice,
`classify_impact`, non una scelta del modello.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from enum import StrEnum
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from pipeline.sources import operator_for_url

ROME = ZoneInfo("Europe/Rome")
SCHEMA_VERSION = 3


class Corridor(StrEnum):
    FREJUS = "frejus"
    MONTE_BIANCO = "monte_bianco"


class Direction(StrEnum):
    IT_FR = "IT_FR"
    FR_IT = "FR_IT"
    ENTRAMBE = "ENTRAMBE"


class Kind(StrEnum):
    CHIUSURA = "CHIUSURA"  # traforo, galleria o tratta chiusi al traffico
    CHIUSURA_SVINCOLO = "CHIUSURA_SVINCOLO"  # solo uscita/ingresso: il transito prosegue
    MICRO_STOP = "MICRO_STOP"  # fermo tecnico breve (posa/rimozione cantiere)
    SENSO_UNICO_ALTERNATO = "SENSO_UNICO_ALTERNATO"
    CANTIERE = "CANTIERE"  # riduzione di corsia o lavori che rallentano i PL


class HgvDetour(StrEnum):
    """Stato della deviazione per un bilico 5 assi 40-44t."""

    APERTA = "APERTA"
    VIETATA = "VIETATA"
    ASSENTE = "ASSENTE"
    # La fonte non dice se la deviazione è praticabile dai 40-44t (o ne cita una
    # generica, es. "réseau secondaire"): non è un blocco certo, va verificato.
    NON_INDICATA = "NON_INDICATA"
    NON_APPLICABILE = "NON_APPLICABILE"


class Impact(StrEnum):
    REGOLARE = "REGOLARE"
    RESTRIZIONE = "RESTRIZIONE"
    BLOCCO_TOTALE = "BLOCCO_TOTALE"


IMPACT_RANK = {Impact.REGOLARE: 0, Impact.RESTRIZIONE: 1, Impact.BLOCCO_TOTALE: 2}


def classify_impact(kind: Kind, hgv_detour: HgvDetour) -> Impact:
    """Regola di dispatch unica: blocco solo se il 40-44t non ha alcun transito.

    Blocco = CHIUSURA con deviazione dichiarata VIETATA o ASSENTE. Tutto il resto
    (deviazione aperta o non indicata, svincoli, micro-stop, cantieri) è restrizione.
    """
    if kind is Kind.CHIUSURA and hgv_detour in (HgvDetour.VIETATA, HgvDetour.ASSENTE):
        return Impact.BLOCCO_TOTALE
    return Impact.RESTRIZIONE


def to_rome(value: datetime) -> datetime:
    """Orari senza fuso = ora locale italiana/francese (stesso fuso, Europe/Rome)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=ROME)
    return value.astimezone(ROME)


class Source(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    url: str
    quote: str = Field(min_length=10, max_length=600)

    @field_validator("url")
    @classmethod
    def _official_only(cls, value: str) -> str:
        if operator_for_url(value) is None:
            raise ValueError(f"fonte fuori whitelist: {value}")
        return value

    @computed_field
    @property
    def operator(self) -> str:
        return operator_for_url(self.url)


class Event(BaseModel):
    """Un singolo evento con finestra oraria continua [start, end)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    corridor: Corridor
    location: str = Field(min_length=3, max_length=120)
    direction: Direction
    kind: Kind
    start: datetime
    end: datetime
    hgv_detour: HgvDetour
    detour_road: str | None = Field(default=None, max_length=80)
    delay_min: int | None = Field(default=None, ge=0, le=600)
    delay_max: int | None = Field(default=None, ge=0, le=600)
    description: str = Field(min_length=3, max_length=300)
    source: Source

    @field_validator("start", "end")
    @classmethod
    def _rome_time(cls, value: datetime) -> datetime:
        return to_rome(value)

    @model_validator(mode="after")
    def _consistency(self) -> Event:
        if self.end <= self.start:
            raise ValueError("end deve essere successivo a start")
        if self.kind is Kind.CHIUSURA and self.hgv_detour is HgvDetour.NON_APPLICABILE:
            # se la fonte tace sulla deviazione il valore corretto è NON_INDICATA
            raise ValueError("una CHIUSURA deve dichiarare lo stato della deviazione PL")
        if self.hgv_detour is HgvDetour.APERTA and not self.detour_road:
            raise ValueError("deviazione APERTA senza strada di deviazione")
        if self.delay_max is not None and self.delay_min is None:
            raise ValueError("delay_max senza delay_min")
        if (
            self.delay_min is not None
            and self.delay_max is not None
            and self.delay_max < self.delay_min
        ):
            raise ValueError("delay_max inferiore a delay_min")
        return self

    @computed_field
    @property
    def impact(self) -> Impact:
        return classify_impact(self.kind, self.hgv_detour)

    @computed_field
    @property
    def id(self) -> str:
        key = "|".join(
            (
                self.corridor,
                self.location.strip().lower(),
                self.direction,
                self.kind,
                self.start.isoformat(),
                self.end.isoformat(),
            )
        )
        return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------
# Contratto di output (public/traffic_data.json, schema v2).
# I campi status/title/details/micro_stops restano per compatibilità con la UI
# attuale; segments ed event_ids sono i dati strutturati che li sostituiranno.
# --------------------------------------------------------------------------


class Segment(BaseModel):
    """Fascia oraria del giorno in minuti dalla mezzanotte (orologio locale).

    Una fascia vale per un solo senso di marcia: un evento in entrambe le direzioni
    produce due fasce identiche, una per binario. Tipi: closed (blocco), restricted
    (il 40-44t passa), unverified (deviazione non indicata: da verificare), micro
    (stop tecnico di almeno 45 minuti).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    direction: Literal["IT_FR", "FR_IT"]
    start_min: int = Field(ge=0, le=1440)
    end_min: int = Field(ge=0, le=1440)
    type: Literal["closed", "restricted", "unverified", "micro"]


class CorridorDay(BaseModel):
    status: Impact
    title: str
    details: str
    micro_stops: str
    event_ids: list[str]
    segments: list[Segment]


class Day(BaseModel):
    date: date
    day_name: str
    is_today: bool
    frejus: CorridorDay
    monte_bianco: CorridorDay


class QuickStatus(BaseModel):
    frejus_next_block: str
    monte_bianco_next_block: str


class Snapshot(BaseModel):
    schema_version: Literal[3] = SCHEMA_VERSION
    last_updated: str  # "YYYY-MM-DD HH:MM" ora di Roma, formato storico letto dalla UI
    generated_at: datetime
    window_start: date
    window_days: int
    quick_status: QuickStatus
    events: list[Event]
    days: list[Day]
