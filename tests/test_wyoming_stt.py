"""Tests of the Wyoming server (homelai_rpi.wyoming_stt), over a real TCP connection with the wyoming client.

No network: Home Assistant is a fake. Run with `python tests/test_wyoming_stt.py` (or pytest).

- With fake Vosk models: describe, languages, grammar from Home Assistant names, token file, audio conversion,
  segments of a pause, refresh.
- With the real Vosk model of a language, if there is one in models/vosk: the real recognizer with the grammar.
"""
import asyncio
import json
import sys
import tempfile
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.info import Describe, Info
from wyoming.server import AsyncTcpServer

from homelai_rpi.config import HomeAssistantConfig, find_vosk_models
from homelai_rpi.wyoming_stt.__main__ import build_info
from homelai_rpi.wyoming_stt.handler import VoskEventHandler
from homelai_rpi.wyoming_stt.languages import Languages, language_code

ok = True


def check(c, m):
    global ok
    print(("OK   " if c else "FAIL "), m)
    ok &= bool(c)


STATES = [
    {"entity_id": "switch.light_salon", "attributes": {"friendly_name": "Luz salón"}},
    {"entity_id": "switch.plug_nevera", "attributes": {"friendly_name": "Nevera"}},
    {"entity_id": "cover.cocina", "attributes": {"friendly_name": "Persiana cocina"}},
    {"entity_id": "switch.light_garaje", "attributes": {"friendly_name": "Garaje"}},   # not in names.json
    {"entity_id": "light.other", "attributes": {}},
]


class FakeHA:
    """HomeAssistantManager with get_states() from memory."""

    def __init__(self, config, states=STATES):
        self.config, self.base_url, self.states, self.calls, self.fail = config, config.url, states, 0, False

    def get_states(self):
        self.calls += 1
        if self.fail:
            raise ConnectionError("Home Assistant is down")
        return self.states


class FakeRecognizer:
    """KaldiRecognizer: says 'segment' each time it ends a segment (every 32000 bytes = 1 s), then the final text."""

    made = []

    def __init__(self, model, rate, phrases):
        self.model, self.rate, self.phrases, self.received = model, rate, phrases, 0
        FakeRecognizer.made.append(self)

    def AcceptWaveform(self, pcm):
        before, self.received = self.received, self.received + len(pcm)
        return before // 32000 != self.received // 32000

    def Result(self):
        return json.dumps({"text": f"segment {self.received // 32000}"})

    def FinalResult(self):
        return json.dumps({"text": f"final {self.model} {self.received}"})


async def transcribe(port, audio=b"", language=None, rate=16000, width=2, channels=1, chunk=3200):
    async with AsyncTcpClient("127.0.0.1", port) as client:
        await client.write_event(Transcribe(language=language).event())
        await client.write_event(AudioStart(rate=rate, width=width, channels=channels).event())
        for i in range(0, len(audio), chunk):
            await client.write_event(AudioChunk(rate=rate, width=width, channels=channels, audio=audio[i:i + chunk]).event())
        await client.write_event(AudioStop().event())
        while True:
            event = await client.read_event()
            if event is None:
                return None
            if Transcript.is_type(event.type):
                return Transcript.from_event(event)


async def describe(port):
    async with AsyncTcpClient("127.0.0.1", port) as client:
        await client.write_event(Describe().event())
        return Info.from_event(await client.read_event())


async def serve(languages, default, new_recognizer=None):
    server = AsyncTcpServer("127.0.0.1", 0)
    kwargs = {"new_recognizer": new_recognizer} if new_recognizer else {}
    await server.start(partial(VoskEventHandler, build_info(languages), languages, default, **kwargs))
    return server, server._server.sockets[0].getsockname()[1]


async def fake_models():
    tmp = Path(tempfile.mkdtemp())
    for name in ("vosk-model-small-es-0.42", "vosk-model-small-en-us-0.15", "vosk-model-small-de-0.15", "README"):
        (tmp / "vosk" / name).mkdir(parents=True)
    (tmp / "vosk" / "vosk-model-small-es-0.42.zip").write_text("")      # a file, not a model
    token_file = tmp / "secrets" / "hass-token"
    ha = FakeHA(HomeAssistantConfig(url="http://ha", token="", token_file=str(token_file)))
    # the real config/: names.json and the templates of es and en (de has none in this copy)
    config = tmp / "config"
    (config / "grammar_templates").mkdir(parents=True)
    (config / "grammars_default").mkdir()
    (config / "names.json").write_text((ROOT / "config" / "names.json").read_text(encoding="utf8"), encoding="utf8")
    for lang in ("es", "en"):
        (config / "grammar_templates" / f"{lang}.json").write_text(
            (ROOT / "config" / "grammar_templates" / f"{lang}.json").read_text(encoding="utf8"), encoding="utf8")
    (config / "grammars_default" / "es.json").write_text(json.dumps(["hola casa"]), encoding="utf8")
    langs = Languages(str(tmp / "vosk"), str(config), ha, load_model=lambda path: Path(path).name)
    return langs, ha, token_file


async def test_fake():
    check(find_vosk_models("/nonexistent") == {}, "no models folder: no languages")
    for value, code in [("es", "es"), ("es-ES", "es"), ("en_US", "en"), ("English", "en"), ("", None), (None, None)]:
        check(language_code(value) == code, f"language_code({value!r}) = {language_code(value)!r}")

    langs, ha, token_file = await fake_models()
    check(langs.codes == ["de", "en", "es"], f"languages from the model folders: {langs.codes}")
    server, port = await serve(langs, "es", FakeRecognizer)
    try:
        info = await describe(port)
        asr = info.asr[0]
        check(asr.name == "homelai-vosk" and asr.installed, "describe: the homelai-vosk ASR program")
        check(sorted(l for m in asr.models for l in m.languages) == ["de", "en", "es"], "describe: one model per language")

        # No token yet: any sentence
        await langs.refresh()
        t = await transcribe(port, b"\0\0" * 1600)
        check(ha.calls == 0, "no token: Home Assistant is not asked")
        check(t.text == "final vosk-model-small-es-0.42 3200" and t.language == "es",
              f"no language: default es, whole audio decoded: {t}")
        check(FakeRecognizer.made[-1].phrases is None, "no token: no grammar (any sentence)")

        # The stack writes the token file: the next refresh reads the names
        token_file.parent.mkdir()
        token_file.write_text("abc\n")
        check(ha.config.current_token() == "abc", "token read from the file")
        await langs.refresh()
        await transcribe(port, b"", language="es")
        es = FakeRecognizer.made[-1].phrases or []
        check("enciende la luz del salon" in es and "enciende la luz del salon comedor" in es,
              "es grammar: light names from names.json")
        check("activa el enchufe del frigorífico" in es, "es grammar: plug, with accents kept")
        check(any("cocina" in p and "persiana" in p for p in es), "es grammar: the cover of the kitchen")
        check("enciende la luz del luz salón" not in es and "enciende la luz del garaje" in es,
              "an entity not in names.json: its friendly name, lower case")
        check("hola casa" in es, "es grammar: the default phrases are added")
        check(not any("cuisine" in p for p in es), "es grammar: no names of other languages")

        t = await transcribe(port, b"", language="en-US")
        en = FakeRecognizer.made[-1].phrases or []
        check(t.language == "en" and any("living room" in p for p in en), f"en-US → en model and en names: {t.language}")

        t = await transcribe(port, b"", language="de")
        check(t.language == "de" and FakeRecognizer.made[-1].phrases is None, "de without templates: any sentence")

        t = await transcribe(port, b"", language="fr")
        check(t.language == "es", "fr without a model: the default language")

        # A pause in the middle: Vosk ends a segment; the text of both parts is kept
        t = await transcribe(port, b"\0\0" * 24000, language="es")
        check(t.text == "segment 1 final vosk-model-small-es-0.42 48000", f"segments are joined: {t.text!r}")

        # 48 kHz stereo is converted to 16 kHz mono: a third, and half
        t = await transcribe(port, b"\1\0" * 2 * 48000, rate=48000, channels=2, chunk=9600)
        check(FakeRecognizer.made[-1].received == 32000, f"48 kHz stereo → 16 kHz mono ({FakeRecognizer.made[-1].received} bytes)")

        # Names change in Home Assistant: the grammar follows; an error keeps the last one
        ha.states = STATES + [{"entity_id": "cover.dormitorio", "attributes": {"friendly_name": "Dormitorio"}}]
        await langs.refresh()
        await transcribe(port, b"", language="es")
        check(any("dormitorio" in p for p in FakeRecognizer.made[-1].phrases), "new entity in HA: in the grammar after refresh")
        ha.fail = True
        await langs.refresh()
        await transcribe(port, b"", language="es")
        check(any("dormitorio" in p for p in FakeRecognizer.made[-1].phrases), "HA down: keeps the last grammar")

        # Several clients at once
        texts = await asyncio.gather(*(transcribe(port, b"\0\0" * 800 * (i + 1), language="es") for i in range(5)))
        check([t.text.split()[-1] for t in texts] == ["1600", "3200", "4800", "6400", "8000"],
              "5 transcriptions at once, each with its own recognizer")
    finally:
        await server.stop()


async def test_real_vosk():
    models = find_vosk_models(str(ROOT / "models" / "vosk"))
    if not models:
        print("SKIP real Vosk: no model in models/vosk")
        return
    language = "es" if "es" in models else sorted(models)[0]
    real =Languages(str(ROOT / "models" / "vosk"), str(ROOT / "config"),
                     FakeHA(HomeAssistantConfig(url="http://ha", token="t")))
    await real.refresh()
    await real.model(language)
    phrases = real.phrases(language)
    check(phrases and len(phrases) > 10, f"real model {Path(models[language]).name}: grammar of {len(phrases or [])} phrases")
    server, port = await serve(real, language)
    try:
        t = await transcribe(port, b"\0\0" * 16000, language=language)
        check(t is not None and t.text == "" and t.language == language, f"real Vosk with the grammar, 1 s of silence: {t}")
    finally:
        await server.stop()


asyncio.run(test_fake())
asyncio.run(test_real_vosk())
print("\nALL OK" if ok else "\nFAILURES")
sys.exit(0 if ok else 1)
