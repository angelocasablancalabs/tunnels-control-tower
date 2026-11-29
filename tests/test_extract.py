import json
from datetime import date

import pytest

from pipeline.extract import build_prompt, build_schema, extract, parse_events
from pipeline.ingest import Corpus, Document

TODAY = date(2026, 11, 29)
URL = "https://www.sftrf.fr/le-tunnel/alternat-et-fermetures/"
QUOTE = "Fermeture totale du tunnel la nuit du 30 novembre de 23h00 à 6h00"


def raw_event(**overrides):
    item = {
        "corridor": "frejus",
        "location": "Traforo T4",
        "direction": "ENTRAMBE",
        "kind": "CHIUSURA",
        "start": "2026-11-30T23:00",
        "end": "2026-12-01T06:00",
        "hgv_detour": "ASSENTE",
        "detour_road": None,
        "delay_min": None,
        "delay_max": None,
        "description": "Chiusura totale notturna Traforo T4",
        "source": {"url": URL, "quote": QUOTE},
    }
    item.update(overrides)
    return item


def corpus(text=f"Informations trafic\n{QUOTE}."):
    return Corpus(documents=[Document("sftrf_t4", "SFTRF", URL, "html", text=text)], reports=[])


def test_schema_limits_urls_and_uses_local_times():
    schema = build_schema([URL, URL])
    event = schema["properties"]["events"]["items"]
    assert event["properties"]["source"]["properties"]["url"]["enum"] == [URL]
    assert event["properties"]["start"] == {"type": "string", "description": event["properties"]["start"]["description"]}
    assert "impact" not in event["properties"] and "id" not in event["properties"]
    assert "$ref" not in json.dumps(schema) and "$defs" not in json.dumps(schema)


def test_prompt_states_the_window():
    prompt = build_prompt(TODAY, 10)
    assert "dal 2026-11-29 al 2026-12-08 inclusi" in prompt


def test_parse_events_keeps_valid_and_reports_invalid():
    raw = json.dumps({"events": [
        raw_event(),
        raw_event(),  # duplicato esatto
        raw_event(end="2026-11-30T22:00"),  # fine prima dell'inizio
        raw_event(start="2026-11-30T23:00:00Z"),  # fuso dichiarato
        raw_event(source={"url": "https://www.example.com/", "quote": QUOTE}),
    ]})
    events, rejected = parse_events(f"```json\n{raw}\n```")
    assert len(events) == 1
    assert [r["reason"].split(":")[0] for r in rejected] == [
        "Value error, end deve essere successivo a start",
        "orario non in formato locale YYYY-MM-DDTHH",
        "Value error, fonte fuori whitelist",
    ]


@pytest.mark.parametrize("raw", ["non è json", "[]", '{"eventi": []}'])
def test_parse_events_rejects_malformed_payloads(raw):
    with pytest.raises(ValueError):
        parse_events(raw)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.interactions = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return type("Interaction", (), {"output_text": item})()


def test_extract_retries_then_succeeds_and_checks_quotes():
    good = json.dumps({"events": [raw_event(), raw_event(
        start="2026-12-01T23:00", end="2026-12-02T06:00", source={"url": URL, "quote": "citazione che non esiste nel testo"}
    )]})
    client = FakeClient([RuntimeError("503"), "troncato {", good])
    sleeps = []
    result = extract(corpus(), today=TODAY, window_days=10, client=client, log=lambda *_: None, sleep=sleeps.append)

    assert result.attempts == 3 and sleeps == [10, 20]
    assert len(result.events) == 2
    assert result.unverified_quotes == [result.events[1].id]

    call = client.calls[-1]
    assert call["model"] == "gemini-3.8-flash"
    assert call["response_format"]["mime_type"] == "application/json"
    assert call["response_format"]["schema"]["properties"]["events"]["type"] == "array"


def test_extract_gives_up_after_max_attempts():
    client = FakeClient([RuntimeError("x")] * 3)
    with pytest.raises(RuntimeError):
        extract(corpus(), today=TODAY, window_days=10, client=client, log=lambda *_: None, sleep=lambda _: None)


def test_extract_refuses_empty_corpus():
    with pytest.raises(ValueError, match="nessun documento"):
        extract(Corpus([], []), today=TODAY, window_days=10, client=FakeClient([]), log=lambda *_: None)
