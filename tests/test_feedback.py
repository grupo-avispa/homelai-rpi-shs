"""Tests of the feedback module of the MQTT example (no MQTT, no Vosk: run with `python tests/test_feedback.py` or pytest)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
# Import the module directly so the heavy package __init__ is not needed
import importlib.util

spec = importlib.util.spec_from_file_location(
    "feedback", os.path.join(os.path.dirname(__file__), "..", "examples", "mqtt", "feedback.py"))
fb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fb)

TEMPLATE = "esp32/config/{room}/audio"


def make(lang="es", rooms=("salon",), enabled=True):
    sent = []
    state = {"lang": lang}
    f = fb.EarFeedback(lambda t, p: sent.append((t, json.loads(p))), TEMPLATE, lambda: state["lang"], rooms, enabled)
    return f, sent, state


def test_event_carries_the_language():
    f, sent, state = make()
    assert f.event("salon", fb.DONE)
    assert sent == [("esp32/config/salon/audio", {"reproducir": "hecho", "idioma": "es"})]
    state["lang"] = "en"
    f.event("salon", fb.NOT_UNDERSTOOD)
    assert sent[-1][1] == {"reproducir": "no_entendido", "idioma": "en"}


def test_room_comes_from_the_audio_topic_and_is_remembered():
    f, sent, _ = make(rooms=())
    assert f.rooms == []
    f.event("cocina", fb.COULD_NOT)
    assert sent[0][0] == "esp32/config/cocina/audio" and f.rooms == ["cocina"]


def test_bad_rooms_and_events_are_refused():
    f, sent, _ = make()
    for room in ("", "a/b", "sa lon", "#", "+", "x" * 41, "salón"):
        assert not f.event(room, fb.DONE), room
    for name in ("", "Hecho", "con espacio", "a" * 29, "es.hecho", "../x"):
        assert not f.event("salon", name), name
    assert sent == []
    f.remember("a/b")
    assert f.rooms == ["salon"]


def test_language_announcement():
    f, sent, state = make(rooms=("salon", "cocina"))
    assert f.announce_language() == 2
    assert sorted(t for t, _ in sent) == ["esp32/config/cocina/audio", "esp32/config/salon/audio"]
    assert all(p == {"idioma": "es"} for _, p in sent)
    sent.clear()
    assert f.announce_language(["despacho"]) == 1 and sent[0][0] == "esp32/config/despacho/audio"
    state["lang"] = "Español"          # not a language code: nothing is sent
    sent.clear()
    assert f.announce_language() == 0 and sent == []
    assert f.event("salon", fb.DONE) and sent[0][1] == {"reproducir": "hecho"}     # phrase without the language


def test_disabled_sends_nothing():
    f, sent, _ = make(enabled=False)
    assert not f.event("salon", fb.DONE) and f.announce_language() == 0 and sent == []


def test_parse_rooms():
    assert fb.parse_rooms("salon, cocina ,,a/b, x y") == ["salon", "cocina"]
    assert fb.parse_rooms("") == [] and fb.parse_rooms(None) == []


def test_the_events_the_ear_knows():
    assert fb.EVENTS == ("hecho", "no_entendido", "no_he_podido", "error")


if __name__ == "__main__":
    import traceback
    bad = 0
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for n, f in tests:
        try:
            f()
        except Exception:
            bad += 1
            print("FAIL", n)
            traceback.print_exc()
    print(f"feedback: {len(tests) - bad}/{len(tests)} tests OK")
    sys.exit(1 if bad else 0)
