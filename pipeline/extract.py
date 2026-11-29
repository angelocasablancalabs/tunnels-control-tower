"""Passo 2 — estrazione degli eventi con Gemini (unico punto che parla col modello).

- Interactions API: client.interactions.create(...) + .output_text (AGENTS.md §4.9).
- Output strutturato: response_format con lo schema JSON generato da `Event`; gli
  URL citabili sono limitati (enum) a quelli effettivamente scaricati.
- Nessun tool di ricerca: il modello vede solo i documenti allegati.
- Ogni evento è validato singolarmente: uno scorretto viene scartato e registrato,
  non fa fallire la run.
"""

from __future__ import annotations

import base64
import copy
import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta

from pydantic import ValidationError

from pipeline.ingest import Corpus
from pipeline.models import Event

MODEL_ID = "gemini-3.8-flash"
TEMPERATURE = 0.1
MAX_ATTEMPTS = 3
RETRY_DELAY_S = 10
LOCAL_TIME_HINT = "Ora locale nel formato YYYY-MM-DDTHH:MM, senza fuso orario"
LOCAL_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")


@dataclass
class Extraction:
    events: list[Event]
    rejected: list[dict] = field(default_factory=list)
    unverified_quotes: list[str] = field(default_factory=list)  # id evento
    raw_text: str = ""
    attempts: int = 0


# --------------------------------------------------------------------------
# Schema
# --------------------------------------------------------------------------


def _inline_refs(node, defs):
    if isinstance(node, dict):
        if "$ref" in node:
            target = defs[node["$ref"].rsplit("/", 1)[-1]]
            return _inline_refs(copy.deepcopy(target), defs)
        return {k: _inline_refs(v, defs) for k, v in node.items() if k not in ("$defs", "title")}
    if isinstance(node, list):
        return [_inline_refs(item, defs) for item in node]
    return node


def build_schema(allowed_urls: list[str]) -> dict:
    """Schema JSON della risposta: {"events": [Event, ...]} senza $ref."""
    event_schema = Event.model_json_schema(mode="validation")
    event = _inline_refs(event_schema, event_schema.get("$defs", {}))
    event["properties"]["source"]["properties"]["url"]["enum"] = sorted(set(allowed_urls))
    # Niente "date-time" RFC 3339: imporrebbe un fuso, e un "Z" scritto su un orario
    # locale sposterebbe l'evento di un'ora. Il modello scrive l'ora locale nuda.
    for key in ("start", "end"):
        event["properties"][key] = {"type": "string", "description": LOCAL_TIME_HINT}
    return {
        "type": "object",
        "properties": {"events": {"type": "array", "items": event}},
        "required": ["events"],
        "additionalProperties": False,
    }


# --------------------------------------------------------------------------
# Prompt e input
# --------------------------------------------------------------------------


def build_prompt(today: date, window_days: int) -> str:
    last = today + timedelta(days=window_days - 1)
    return f"""Sei un analista della centrale operativa per il trasporto pesante Italia-Francia.
Oggi è {today:%Y-%m-%d} (ora di Roma). Periodo da coprire: dal {today:%Y-%m-%d} al {last:%Y-%m-%d} inclusi.

COMPITO
Leggi SOLO i documenti allegati (pagine e PDF ufficiali dei gestori) ed estrai OGNI evento che
modifica la circolazione di un bilico 5 assi 40-44t (H 4,00 m, L 16,5 m, merci ordinarie, non ADR,
non trasporti eccezionali) nel periodo indicato, compresi gli eventi iniziati prima e ancora in corso.
Non usare conoscenze esterne e non inventare: se un evento non è scritto nei documenti, non esiste.
Riporta solo fatti: la classificazione di impatto la calcola il sistema.

CORRIDOI (campo corridor)
- frejus: Traforo del Fréjus T4, A43 Maurienne, A32 Torino-Bardonecchia e relative deviazioni.
- monte_bianco: Traforo del Monte Bianco, A40, RN205, A5 Aosta-Courmayeur e relative deviazioni.
Eventi su strade diverse da queste: ignorali.

UN EVENTO = UNA FINESTRA ORARIA CONTINUA
- Chiusure ripetute su più notti: un evento per ogni notte (4 notti = 4 eventi).
- Una finestra notturna 22:00-06:00 inizia la sera e finisce il mattino del giorno dopo.
- Cantieri o sensi unici continui di più giorni: un solo evento dall'inizio alla fine.
- start ed end in ora locale, formato "YYYY-MM-DDTHH:MM", senza fuso orario.
- Se il documento separa le due direzioni con orari diversi, crea un evento per direzione.

CAMPI
- kind: CHIUSURA (traforo, galleria o tratta chiusi al traffico); MICRO_STOP (fermo tecnico breve,
  es. posa o rimozione cantiere); SENSO_UNICO_ALTERNATO; CANTIERE (riduzioni di corsia o lavori
  che rallentano i mezzi pesanti).
- hgv_detour, per le CHIUSURE: APERTA se il documento indica una deviazione percorribile dai 40-44t;
  VIETATA se la deviazione è interdetta ai mezzi pesanti (limiti di peso o sagoma, "interdit aux PL");
  ASSENTE se non esiste itinerario alternativo o il documento non ne indica uno.
  Per gli altri tipi: NON_APPLICABILE.
- detour_road: strada di deviazione (es. "RD 1006"), obbligatoria se hgv_detour è APERTA.
- delay_min / delay_max: ritardo stimato in minuti, solo se scritto nel documento; altrimenti null.
- direction: IT_FR, FR_IT oppure ENTRAMBE (se il documento non distingue: ENTRAMBE).
- location: opera o tratta (es. "Traforo T4", "A43 galleria d'Orelle").
- description: frase breve in italiano SENZA orari né durate, che il sistema aggiunge da sé
  (es. "Chiusura notturna A43 galleria d'Orelle").
- source.url: l'URL del documento da cui proviene l'evento, copiato da una riga "URL:" qui sotto.
- source.quote: citazione testuale breve (10-600 caratteri) copiata parola per parola dal
  documento, nella lingua originale, che dimostra l'evento.

Se nel periodo non ci sono eventi, restituisci {{"events": []}}."""


def build_input(prompt: str, corpus: Corpus) -> list:
    from google.genai import interactions

    parts = [interactions.TextContent(text=prompt)]
    for index, doc in enumerate(corpus.documents, start=1):
        header = f"### DOCUMENTO {index}/{len(corpus.documents)} — {doc.label}\nURL: {doc.url}"
        if doc.kind == "pdf":
            parts.append(interactions.TextContent(text=f"{header}\nIl PDF è allegato subito dopo."))
            parts.append(
                interactions.DocumentContent(
                    data=base64.b64encode(doc.data).decode("ascii"),
                    mime_type="application/pdf",
                )
            )
        else:
            parts.append(interactions.TextContent(text=f"{header}\n\n{doc.text}"))
    return parts


# --------------------------------------------------------------------------
# Parsing e verifica
# --------------------------------------------------------------------------


def _strip_fences(text: str) -> str:
    text = (text or "").strip()
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    return match.group(1).strip() if match else text


def parse_events(raw_text: str) -> tuple[list[Event], list[dict]]:
    """JSON non valido -> ValueError (la run riprova). Evento non valido -> scartato."""
    try:
        payload = json.loads(_strip_fences(raw_text))
    except json.JSONDecodeError as err:
        raise ValueError(f"JSON non valido: {err}") from err
    items = payload.get("events") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("risposta priva della lista 'events'")

    events: dict[str, Event] = {}
    rejected: list[dict] = []
    for item in items:
        bad_times = [
            k for k in ("start", "end")
            if not (isinstance(item, dict) and LOCAL_TIME_RE.match(str(item.get(k, ""))))
        ]
        if bad_times:
            rejected.append({"reason": f"orario non in formato locale YYYY-MM-DDTHH:MM: {bad_times}", "raw": item})
            continue
        try:
            event = Event.model_validate(item)
        except ValidationError as err:
            reasons = "; ".join(e["msg"] for e in err.errors())
            rejected.append({"reason": reasons, "raw": item})
            continue
        events.setdefault(event.id, event)
    return list(events.values()), rejected


def _normalize(text: str) -> str:
    text = text.lower().replace("’", "'").replace("‘", "'").replace("«", '"').replace("»", '"')
    text = re.sub(r"[‐-―−]", "-", text)
    return re.sub(r"\s+", " ", text).strip()


def unverified_quotes(events: list[Event], corpus: Corpus) -> list[str]:
    """Id degli eventi da pagine HTML la cui citazione non compare nel testo scaricato.

    Le citazioni dai PDF non sono verificabili qui (il PDF va al modello in binario).
    """
    html_text = {d.url: _normalize(d.text) for d in corpus.documents if d.kind == "html"}
    return [
        e.id
        for e in events
        if e.source.url in html_text and _normalize(e.source.quote) not in html_text[e.source.url]
    ]


# --------------------------------------------------------------------------
# Chiamata
# --------------------------------------------------------------------------


def call_model(client, parts: list, schema: dict) -> str:
    from google.genai import interactions

    interaction = client.interactions.create(
        model=MODEL_ID,
        input=parts,
        response_format={"type": "text", "mime_type": "application/json", "schema": schema},
        generation_config=interactions.GenerationConfig(temperature=TEMPERATURE),
    )
    text = getattr(interaction, "output_text", None)
    if not text:
        raise ValueError("risposta del modello priva di output_text")
    return text


def extract(corpus: Corpus, *, today: date, window_days: int, client, log=print, sleep=time.sleep) -> Extraction:
    if corpus.is_empty:
        raise ValueError("nessun documento raccolto: estrazione non eseguita")

    schema = build_schema(corpus.urls)
    parts = build_input(build_prompt(today, window_days), corpus)
    delay = RETRY_DELAY_S

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            log(f"📡 Chiamata {MODEL_ID} (tentativo {attempt}/{MAX_ATTEMPTS})...")
            raw_text = call_model(client, parts, schema)
            events, rejected = parse_events(raw_text)
        except Exception as err:
            log(f"⚠️ Tentativo {attempt} non riuscito: {type(err).__name__}: {str(err)[:300]}")
            if attempt == MAX_ATTEMPTS:
                raise
            log(f"⏳ Attesa {delay}s...")
            sleep(delay)
            delay *= 2
            continue

        return Extraction(
            events=events,
            rejected=rejected,
            unverified_quotes=unverified_quotes(events, corpus),
            raw_text=raw_text,
            attempts=attempt,
        )

    raise RuntimeError("estrazione non riuscita")  # pragma: no cover
