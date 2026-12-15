"""Tests of the logic of the MQTT example, examples/mqtt/run.py (feedback and live language switch) with fake Vosk, paho and Home Assistant.

No network, no models: run with `python tests/test_run_logic.py`. Vosk and paho are replaced by stubs when they are
not installed, and the Vosk models / grammar templates of es and en are created empty in a temporary folder.
"""
import importlib.util, json, os, sys, tempfile, types
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT + "/src")
sys.path.insert(0, ROOT + "/examples/mqtt")     # run.py imports its feedback module
os.environ.update({"HA_URL": "http://x", "HA_TOKEN": "t"})

# módulos que no están instalados
vosk = types.ModuleType("vosk"); vosk.Model = lambda p: object(); vosk.KaldiRecognizer = lambda *a, **k: object()
paho = types.ModuleType("paho"); mqttpkg = types.ModuleType("paho.mqtt"); client = types.ModuleType("paho.mqtt.client")
try:
    import vosk as _real_vosk, paho.mqtt.client as _real_paho       # noqa: installed → stubs are still used (no models)
except ImportError:
    pass
class FakeClient:
    def __init__(self): self.sent = []; self.on_message = None; self.on_connect = None; self.subs = []
    def publish(self, topic, payload=None, qos=0, retain=False): self.sent.append((topic, payload))
    def subscribe(self, t): self.subs.append(t)
    def connect(self, *a): pass
    def loop_forever(self): pass
client.Client = FakeClient
sys.modules.update({"vosk": vosk, "paho": paho, "paho.mqtt": mqttpkg, "paho.mqtt.client": client})

spec = importlib.util.spec_from_file_location("run", ROOT + "/examples/mqtt/run.py")
run = importlib.util.module_from_spec(spec); spec.loader.exec_module(run)

import feedback as fb

class FakeHA:
    def __init__(self): self.ok = True; self.calls = []
    def control_switch(self, n, a): self.calls.append(("switch", n, a)); return self.ok
    def control_cover(self, n, a): self.calls.append(("cover", n, a)); return self.ok
class FakeNLU:
    def __init__(self): self.result = ("encender_luz", "salon"); self.valid = {}
    def parse(self, t): return self.result
    def is_valid_entity(self, e, room): return bool(e)
    def resolve_entity(self, e): return e
    def is_room_intent(self, i): return True
    def set_valid_entities(self, v): self.valid = v
class FakeVosk:
    def __init__(self, text="enciende la luz del salon"): self.text = text
    def recognize(self, b): return self.text

TMP = tempfile.mkdtemp()
for d in ("vosk-model-small-es-0.42", "vosk-model-small-en-us-0.15"):
    os.makedirs(os.path.join(TMP, "vosk", d))
os.makedirs(os.path.join(TMP, "templates"))
for l in ("es", "en"):
    open(os.path.join(TMP, "templates", f"{l}.json"), "w").write("{}")

def make():
    a = object.__new__(run.VoiceAssistant)
    a.config = run.MqttAppConfig(VOSK_MODELS_DIR=os.path.join(TMP, "vosk"), GRAMMAR_TEMPLATES_DIR=os.path.join(TMP, "templates"))
    a.mqtt_client = FakeClient()
    a.vosk, a.nlu = FakeVosk(), FakeNLU()
    a.feedback = fb.EarFeedback(lambda t, p: a.mqtt_client.publish(t, p), a.config.MQTT_FEEDBACK_TOPIC,
                                lambda: a.config.LANGUAGE, fb.parse_rooms(a.config.FEEDBACK_ROOMS), a.config.FEEDBACK_ENABLED)
    a.catalog = types.SimpleNamespace(valid_entities=lambda lang, ids: {"sala": [lang]})
    run.ha_manager = FakeHA()
    return a

def msg(topic, payload=b"\0\0"): return types.SimpleNamespace(topic=topic, payload=payload)
def fbk(a): return [(t, json.loads(p)) for t, p in a.mqtt_client.sent if t.startswith("esp32/config/")]
ok = True
def check(c, m):
    global ok
    print(("OK   " if c else "FALLO"), m); ok &= bool(c)

a = make()
check(a.config.AUDIO_TOPICS == ["esp32/audio/#", "esp32/comando/#"], f"escucha los dos topics de audio: {a.config.AUDIO_TOPICS}")
a._on_message(None, None, msg("esp32/comando/salon"))
check(run.ha_manager.calls == [("switch", "salon", "on")] and fbk(a) == [("esp32/config/salon/audio", {"reproducir": "hecho", "idioma": "es"})], f"éxito → «hecho»: {fbk(a)}")
a = make(); run.ha_manager.ok = False; a._on_message(None, None, msg("esp32/audio/cocina"))
check(fbk(a) == [("esp32/config/cocina/audio", {"reproducir": "no_he_podido", "idioma": "es"})], f"HA falla → «no_he_podido» en la sala del audio: {fbk(a)}")
a = make(); a.vosk.text = ""; a._on_message(None, None, msg("esp32/audio/salon"))
check(fbk(a)[0][1]["reproducir"] == "no_entendido" and a.mqtt_client.sent[0][0] == "homelai/error", "sin texto → «no_entendido» y error en homelai/error")
a = make(); a.nlu.result = (None, None); a._on_message(None, None, msg("esp32/audio/salon"))
check(fbk(a)[0][1]["reproducir"] == "no_entendido", "sin intent → «no_entendido»")
a = make(); a.nlu.result = ("intent_raro", "salon"); a._on_message(None, None, msg("esp32/audio/salon"))
check(fbk(a)[0][1]["reproducir"] == "no_entendido" and not run.ha_manager.calls, "intent sin acción → «no_entendido» y no toca HA")
a = make(); a.nlu.is_valid_entity = lambda e, r: False; a.nlu.is_room_intent = lambda i: False
a._on_message(None, None, msg("esp32/audio/salon"))
check(fbk(a)[0][1]["reproducir"] == "no_he_podido" and not run.ha_manager.calls, "entidad que no existe → «no_he_podido» y no toca HA")
a = make(); a.nlu.is_valid_entity = lambda e, r: False                 # intent de sala + «la cocina» que no existe en HA
a._on_message(None, None, msg("esp32/audio/salon"))
check(not run.ha_manager.calls and fbk(a)[0][1]["reproducir"] == "no_he_podido" and any(t == "homelai/error" for t, _ in a.mqtt_client.sent),
      "«luz de la cocina» sin cocina en HA: NO enciende la sala del ESP, dice «no_he_podido» y publica el error")
a = make(); a.nlu.result = ("encender_luz", None); a._on_message(None, None, msg("esp32/audio/salon"))
check(run.ha_manager.calls == [("switch", "salon", "on")], "«enciende la luz» sin nombre: sí usa la sala del ESP")
a = make(); a.vosk.recognize = lambda b: (_ for _ in ()).throw(RuntimeError("boom")); a._on_message(None, None, msg("esp32/audio/salon"))
check(fbk(a)[0][1]["reproducir"] == "error", "excepción → «error»")
a = make(); run.ha_manager = FakeHA(); a.nlu.result = ("subir_persiana", "salon"); a._on_message(None, None, msg("esp32/audio/salon"))
check(run.ha_manager.calls == [("cover", "salon", "raise")], "persiana: control_cover(raise)")
a = make(); a.feedback.enabled = False; a._on_message(None, None, msg("esp32/audio/salon"))
check(fbk(a) == [], "FEEDBACK_ENABLED=false: no manda nada")

# --- idioma ---
a = make(); built = []
a._update_grammars = lambda: {"sala": {"salon"}}
run.VoskRecognizer = lambda cfg: built.append(cfg.LANGUAGE) or FakeVosk()
a._on_message(None, None, msg("homelai/config/language", b"english"))
check(a.config.LANGUAGE == "en" and built == ["en"], f"«english» → en: Vosk recargado ({built})")
check(a.nlu.valid == {"sala": ["en"]}, "DIET: entidades válidas del idioma nuevo")
check(fbk(a) == [("esp32/config/salon/audio", {"idioma": "en"})], f"avisa a la oreja: {fbk(a)}")
a.mqtt_client.sent.clear(); a._on_message(None, None, msg("homelai/config/language", b"en"))
check(built == ["en"] and fbk(a) == [("esp32/config/salon/audio", {"idioma": "en"})], "mismo idioma: no recarga, solo avisa")
a.mqtt_client.sent.clear(); a._on_message(None, None, msg("homelai/config/language", b"klingon"))
check(a.config.LANGUAGE == "en" and fbk(a) == [], "idioma desconocido: se queda como estaba y no avisa")
a.mqtt_client.sent.clear(); a._on_message(None, None, msg("homelai/config/language", b"fr"))
check(a.config.LANGUAGE == "en" and fbk(a) == [], "sin modelo Vosk de «fr»: se queda como estaba")
a._on_message(None, None, msg("homelai/config/language", b""))
check(a.config.LANGUAGE == "en", "mensaje vacío: se ignora")
run.VoskRecognizer = lambda cfg: (_ for _ in ()).throw(RuntimeError("modelo roto"))
a.mqtt_client.sent.clear(); a._on_message(None, None, msg("homelai/config/language", "español".encode()))
check(a.config.LANGUAGE == "en" and fbk(a) == [], "si el modelo nuevo no carga: rollback al idioma anterior")
run.VoskRecognizer = lambda cfg: FakeVosk()
a._on_message(None, None, msg("homelai/config/language", "español".encode()))
check(a.config.LANGUAGE == "es" and fbk(a)[-1][1] == {"idioma": "es"}, "«español» → es")
a.mqtt_client.sent.clear(); a._on_message(None, None, msg("esp32/audio/salon"))
check(fbk(a)[0][1] == {"reproducir": "hecho", "idioma": "es"}, "la siguiente respuesta ya lleva el idioma nuevo")

# --- conexión ---
a = make(); a._on_connect(None, None, {}, 0)
check(a.mqtt_client.subs == ["esp32/audio/#", "esp32/comando/#", "homelai/config/language"], f"suscripciones en on_connect: {a.mqtt_client.subs}")
check(fbk(a) == [("esp32/config/salon/audio", {"idioma": "es"})], "al conectar anuncia el idioma")
# ── el idioma al arrancar: input_select.language, y input_text.language si no hay selector
def states(**d):
    run.ha_manager = types.SimpleNamespace(get_entity_state=lambda e: ({"state": d[e]} if e in d else None))
a = make(); states(**{"input_select.language": "english", "input_text.language": "español"}); a._sync_from_home_assistant()
check(a.config.LANGUAGE == "en", "arranque: manda el input_select (english) sobre el input_text")
a = make(); states(**{"input_text.language": "english"}); a._sync_from_home_assistant()
check(a.config.LANGUAGE == "en", "arranque: sin selector, usa el input_text antiguo")
a = make(); states(**{"input_select.language": "unknown", "input_text.language": "english"}); a._sync_from_home_assistant()
check(a.config.LANGUAGE == "en", "arranque: un selector «unknown» se ignora y se prueba el siguiente")
a = make(); states(); a._sync_from_home_assistant()
check(a.config.LANGUAGE == "es", "arranque: sin ninguno, se queda el idioma por defecto")
a = make(); states(**{"input_select.language": "klingon"}); a._sync_from_home_assistant()
check(a.config.LANGUAGE == "es", "arranque: un idioma sin modelo se ignora")

# ── los nombres de los cinco idiomas que ofrece el selector de HA (y los códigos)
from homelai_rpi.config import normalize_language as nl
for v, c in [("español", "es"), ("english", "en"), ("deutsch", "de"), ("français", "fr"), ("italiano", "it"),
             ("Français", "fr"), ("fr", "fr"), ("klingon", None)]:
    check(nl(v) == c, f"normalize_language({v!r}) = {nl(v)!r}")

print("\nTODO OK" if ok else "\nHAY FALLOS"); sys.exit(0 if ok else 1)
