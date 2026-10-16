#!/usr/bin/env python3
"""
HomeLAI benchmark: latency, accuracy (WER + commands) and storage per language.

Measures, for every language with a Vosk model:
  * Latency of each stage (STT, NLU) and of the whole pipeline (audio -> intent/entity):
    mean, median, p95 and MAX (global worst case), and the real-time factor (RTF) of the STT.
  * Accuracy: WER of the ASR (corpus level: total word errors / total reference words), and
    command accuracy end to end (wake word + intent + entity), plus the NLU alone on the
    reference text. With --min-accuracy (default 0.85) the run PASSES or FAILS.
  * Storage needed to install 1..N languages (ASR model + NLU model) and the language count.
  * RAM added by loading each language.

The test audio is a folder per language with `name.wav` (any sample rate, 16-bit PCM),
`name.txt` (what is said, including the wake word) and optionally `name.json`
({"intent": "encender_luz", "entity": "cocina"}). Record yours with the same microphone
script you use for the system, or generate synthetic audio with --tts espeak (optimistic WER).
Alternatively, --mqtt measures LIVE the audio the ESP32 ears publish, as it arrives (nothing is stored).

Usage (from the repository root, with the NLU server running for the NLU part):
    uv run scripts/benchmark.py --tts espeak --wake-word es=oreja en=computer fr=ordinateur de=computer it=computer
    uv run scripts/benchmark.py --mqtt --per-template 1 --wake-word es=oreja en=computer   # live, guided
    uv run scripts/benchmark.py --mqtt --free --langs es       # live, say anything: latency only
    uv run scripts/benchmark.py --audio-dir my_audio --langs es en --runs 10 --output vosk.json
    uv run scripts/benchmark.py --no-grammar                  # unconstrained Vosk (fair ASR comparison)
    uv run scripts/benchmark.py --asr nemo --output nemo.json  # NeMo ASR (needs nemo_toolkit), ASR only
    uv run scripts/benchmark.py --compare vosk.json nemo.json  # side by side

Run it on the target hardware (the Raspberry Pi) for meaningful latencies.
"""

import argparse
import json
import logging
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
import string
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

SAMPLE_RATE = 16000
ESPEAK_VOICES = {"es": "es", "en": "en-us", "fr": "fr", "de": "de", "it": "it"}
NEMO_MODELS = {
    "es": "nvidia/stt_es_fastconformer_hybrid_large_pc",
    "en": "nvidia/stt_en_fastconformer_hybrid_large_pc",
    "fr": "nvidia/stt_fr_fastconformer_hybrid_large_pc",
    "de": "nvidia/stt_de_fastconformer_hybrid_large_pc",
    "it": "nvidia/stt_it_fastconformer_hybrid_large_pc",
}

log = logging.getLogger("benchmark")


# --------------------------------------------------------------------------- helpers

def normalize(text: str) -> str:
    """Lower case, no accents and no punctuation (same as the service's clean_text)."""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    no_accents = "".join(c for c in nfkd if not unicodedata.combining(c))
    return no_accents.translate(str.maketrans("", "", string.punctuation)).strip()


def word_errors(reference: str, hypothesis: str):
    """(edit distance in words, number of reference words)."""
    ref, hyp = normalize(reference).split(), normalize(hypothesis).split()
    d = list(range(len(hyp) + 1))
    for i in range(1, len(ref) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(hyp) + 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (ref[i - 1] != hyp[j - 1]))
            prev = cur
    return d[len(hyp)], len(ref)


def summarize(seconds):
    """Statistics in ms of a list of durations in seconds."""
    if not seconds:
        return {}
    ms = sorted(s * 1000 for s in seconds)
    p95 = ms[max(0, int(round(0.95 * len(ms))) - 1)]
    return {"n": len(ms), "mean_ms": round(statistics.mean(ms), 2), "median_ms": round(statistics.median(ms), 2),
            "p95_ms": round(p95, 2), "max_ms": round(ms[-1], 2)}


def dir_size_mb(path) -> float:
    path = Path(path)
    if path.is_file():
        return path.stat().st_size / 2**20
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 2**20


def rss_mb():
    """Resident memory of this process (Linux)."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass
    return None


def resample_int16(data: np.ndarray, sr: int) -> np.ndarray:
    if sr == SAMPLE_RATE:
        return data
    n = int(round(len(data) * SAMPLE_RATE / sr))
    out = np.interp(np.linspace(0, len(data) - 1, n), np.arange(len(data)), data.astype(np.float32))
    return out.astype(np.int16)


def read_wav(path) -> np.ndarray:
    """16-bit PCM WAV -> mono int16 at 16 kHz (the format of the MQTT payload)."""
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError(f"{path}: only 16-bit PCM WAV is supported (convert with ffmpeg -ar 16000 -ac 1)")
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        if w.getnchannels() > 1:
            data = data.reshape(-1, w.getnchannels()).mean(axis=1).astype(np.int16)
        return resample_int16(data, w.getframerate())


def write_wav(path, data: np.ndarray):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(data.tobytes())


# --------------------------------------------------------------------------- dataset

def load_catalog_names(names_path, lang):
    """{kind: [names]} of the entities flagged "ha" in the catalog (all of them if none is flagged)."""
    data = json.loads(Path(names_path).read_text(encoding="utf8"))
    out = {}
    for kind, entries in data.items():
        flagged = [e for e in entries.values() if e.get("ha")] or list(entries.values())
        out[kind] = [(n, key) for key, e in entries.items() if e in flagged for n in e["names"].get(lang, [])]
    return out


def build_prompts(lang, wake_word, per_template, seed, names_path):
    """Labeled phrases to say/synthesize: [{"text", "intent", "entity"}] (benchmark/phrases.json x catalog names)."""
    phrases = json.loads((ROOT / "benchmark" / "phrases.json").read_text(encoding="utf8"))[lang]
    names = load_catalog_names(names_path, lang)
    kind_names = {"light": names.get("sala", []), "cover": names.get("sala", []),
                  "plug": names.get("dispositivo", []), "stop": [(None, None)]}
    rng = random.Random(seed)
    prompts = []
    for row in phrases:
        pool = kind_names[row["kind"]]
        for name, key in rng.sample(pool, min(per_template if row["kind"] != "stop" else 1, len(pool))):
            text = row["template"].replace("{keyword}", wake_word)
            prompts.append({"text": text.replace("{name}", name) if name else text,
                            "intent": row["intent"], "entity": key})
    return prompts


def save_sample(stem, pcm, prompt):
    """Write name.wav (16 kHz mono), name.txt (reference) and name.json (expected intent/entity)."""
    write_wav(stem.with_suffix(".wav"), pcm)
    stem.with_suffix(".txt").write_text(prompt["text"] + "\n", encoding="utf8")
    stem.with_suffix(".json").write_text(
        json.dumps({"intent": prompt["intent"], "entity": prompt["entity"]}, ensure_ascii=False), encoding="utf8")


def synthesize_dataset(lang, audio_dir, wake_word, per_template, seed, names_path):
    """Generate wav/txt/json files with espeak-ng from the labeled phrases (benchmark/phrases.json)."""
    if not shutil.which("espeak-ng"):
        raise SystemExit("espeak-ng is not installed (sudo apt install espeak-ng) or use --audio-dir with recordings")
    out_dir = Path(audio_dir) / lang
    out_dir.mkdir(parents=True, exist_ok=True)
    for count, prompt in enumerate(build_prompts(lang, wake_word, per_template, seed, names_path)):
        stem = out_dir / f"{count:03d}"
        if stem.with_suffix(".wav").exists():
            continue
        raw = subprocess.run(["espeak-ng", "-v", ESPEAK_VOICES.get(lang, lang), "-s", "150", "--stdout", prompt["text"]],
                             check=True, capture_output=True).stdout
        fd, tmp_name = tempfile.mkstemp(suffix=".wav")
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        save_sample(stem, read_wav(tmp_name), prompt)
        os.unlink(tmp_name)
    return out_dir


class MqttCapture:
    """Receives the audio that the ESP32 devices publish (raw int16 PCM, 16 kHz, mono)."""

    def __init__(self, broker, port, topic):
        import queue
        import paho.mqtt.client as mqtt
        self.queue = queue.Queue()
        self.topic = topic
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_message = lambda c, u, msg: self.queue.put((msg.topic, bytes(msg.payload)))
        self.client.connect(broker, port, 60)
        self.client.subscribe(topic)
        self.client.loop_start()

    def next_audio(self, timeout, min_seconds=0.2):
        """(topic, int16 samples) of the next audio message, or None after `timeout` seconds."""
        import queue
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                topic, payload = self.queue.get(timeout=max(0.1, deadline - time.time()))
            except queue.Empty:
                return None
            pcm = np.frombuffer(payload[: len(payload) // 2 * 2], dtype=np.int16)
            if len(pcm) >= min_seconds * SAMPLE_RATE:
                return topic, pcm
        return None

    def drain(self):
        while not self.queue.empty():
            self.queue.get_nowait()

    def close(self):
        self.client.loop_stop()
        self.client.disconnect()


def collect_samples(audio_dir, lang):
    samples = []
    for wav in sorted((Path(audio_dir) / lang).glob("*.wav")):
        txt = wav.with_suffix(".txt")
        if not txt.exists():
            log.warning(f"{wav}: no .txt with the reference, skipped")
            continue
        label = json.loads(wav.with_suffix(".json").read_text(encoding="utf8")) if wav.with_suffix(".json").exists() else {}
        samples.append({"wav": wav, "reference": txt.read_text(encoding="utf8").strip(),
                        "intent": label.get("intent"), "entity": label.get("entity")})
    return samples


# --------------------------------------------------------------------------- backends

class VoskBackend:
    """Vosk + NLU, built with the same classes and grammar generation as scripts/run.py."""

    name = "vosk"

    def __init__(self, args, workdir):
        from homelai_rpi.config import Config
        from homelai_rpi.entities import EntityCatalog
        from homelai_rpi.grammar import build_grammar
        from homelai_rpi.vosk.vosk_recognizer import VoskRecognizer
        from homelai_rpi.diet.diet_client import DIETClient
        logging.getLogger().setLevel(logging.WARNING)
        self.args, self.workdir = args, workdir
        self.classes = dict(Config=Config, EntityCatalog=EntityCatalog, build_grammar=build_grammar,
                            VoskRecognizer=VoskRecognizer, DIETClient=DIETClient)
        self.nlu_ok = None

    def available_languages(self):
        langs = []
        for lang in ("es", "en", "fr", "de", "it"):
            cfg = self.classes["Config"](LANGUAGE=lang, VOSK_MODELS_DIR=str(self.args.vosk_models))
            try:
                cfg.VOSK_MODEL_PATH
                if Path(cfg.GRAMMAR_TEMPLATES_PATH).is_file():
                    langs.append(lang)
            except FileNotFoundError:
                pass
        return langs

    def load(self, lang):
        C = self.classes
        self.cfg = C["Config"](LANGUAGE=lang, WAKE_WORD=self.args.wake_words.get(lang, C["Config"]().WAKE_WORD),
                               VOSK_MODELS_DIR=str(self.args.vosk_models), GRAMMARS_DIR=self.workdir)
        self.catalog = C["EntityCatalog"](self.cfg.NAMES_PATH)
        valid = self.catalog.valid_entities(lang)
        templates = json.loads(Path(self.cfg.GRAMMAR_TEMPLATES_PATH).read_text(encoding="utf8"))
        grammar = C["build_grammar"](templates, {"light": valid["sala"], "cover": valid["sala"],
                                                 "plug": valid["dispositivo"]}, self.cfg.WAKE_WORD)
        Path(self.cfg.GRAMMARS_PATH).write_text(json.dumps(grammar, ensure_ascii=False), encoding="utf8")
        rss0, t0 = rss_mb(), time.perf_counter()
        self.rec = C["VoskRecognizer"](self.cfg)
        if self.args.no_grammar:
            from vosk import KaldiRecognizer
            self.rec.recognizer = KaldiRecognizer(self.rec.model, SAMPLE_RATE)
        load_s = time.perf_counter() - t0
        self.rec.recognize(np.zeros(SAMPLE_RATE // 2, dtype=np.int16).tobytes())  # first call is slower; not measured
        self.nlu = C["DIETClient"](self.cfg, self.catalog) if not self.args.no_nlu else None
        self.cfg_wake = self.cfg.WAKE_WORD
        return {"load_s": round(load_s, 2), "rss_delta_mb": round(rss_mb() - rss0, 1) if rss0 else None,
                "grammar_phrases": len(grammar), "wake_word": self.cfg_wake}

    def asr_files(self, lang):
        return Path(self.cfg.VOSK_MODEL_PATH)

    def transcribe(self, pcm: np.ndarray) -> str:
        return self.rec.recognize(pcm.tobytes())

    def check_nlu(self):
        """True if the NLU server answers (checked once)."""
        if self.nlu is None:
            return False
        if self.nlu_ok is None:
            import requests
            try:
                requests.get(self.cfg.NLU_URL.rsplit("/", 1)[0] + "/health", timeout=3).raise_for_status()
                self.nlu_ok = True
            except Exception as e:
                log.warning(f"NLU server not available at {self.cfg.NLU_URL} ({e}); NLU metrics skipped")
                self.nlu_ok = False
        return self.nlu_ok

    def command_of(self, text):
        words = text.split()
        if not words or words[0] != self.cfg_wake:
            return None
        return " ".join(words[1:]) or None

    def parse(self, command):
        """(intent, entity id) as the assistant would resolve them."""
        intent, entity = self.nlu.parse(command)
        return intent, (self.nlu.resolve_entity(entity) if entity else None)


class NemoBackend:
    """NeMo FastConformer (the ASR of smarthome_stt). ASR only: no wake word, no NLU."""

    name = "nemo"

    def __init__(self, args, workdir):
        import torch
        import nemo.collections.asr as nemo_asr
        self.torch, self.nemo_asr, self.args = torch, nemo_asr, args
        self.device = args.device if (args.device == "cpu" or torch.cuda.is_available()) else "cpu"

    def available_languages(self):
        return list(NEMO_MODELS)

    def load(self, lang):
        rss0, t0 = rss_mb(), time.perf_counter()
        self.model_name = NEMO_MODELS[lang]
        self.model = self.nemo_asr.models.ASRModel.from_pretrained(model_name=self.model_name)
        self.model = (self.model.cuda() if self.device == "cuda" else self.model.cpu()).eval()
        with self.torch.inference_mode():
            self.model.transcribe([np.zeros(SAMPLE_RATE, dtype=np.float32)], batch_size=1)
        return {"load_s": round(time.perf_counter() - t0, 2), "model": self.model_name,
                "rss_delta_mb": round(rss_mb() - rss0, 1) if rss0 else None}

    def asr_files(self, lang):
        stem = NEMO_MODELS[lang].split("/")[-1]
        hits = list((Path.home() / ".cache").rglob(f"{stem}.nemo"))
        return hits[0] if hits else None

    def transcribe(self, pcm: np.ndarray) -> str:
        with self.torch.inference_mode():
            out = self.model.transcribe([pcm.astype(np.float32) / 32768.0], batch_size=1)
        return (out[0].text if out else "").strip()

    def check_nlu(self):
        return False


# --------------------------------------------------------------------------- benchmark

def measure(backend, pcm, name, reference, intent, entity, use_nlu, runs, warmup):
    """Process one audio (in memory) the way the service does and return its metrics row."""
    if warmup:
        backend.transcribe(pcm)  # not measured
    stt_times, text = [], ""
    for _ in range(max(1, runs)):
        t0 = time.perf_counter()
        text = backend.transcribe(pcm)
        stt_times.append(time.perf_counter() - t0)
    row = {"file": name, "audio_s": round(len(pcm) / SAMPLE_RATE, 2), "stt_s": statistics.median(stt_times),
           "reference": reference, "hypothesis": text, "word_errors": 0, "ref_words": 0}
    if reference:
        row["word_errors"], row["ref_words"] = word_errors(reference, text)
    if use_nlu:
        command = backend.command_of(text)
        row["wake_ok"] = command is not None
        nlu_s, got_intent, got_entity = 0.0, None, None
        if command:
            t0 = time.perf_counter()
            got_intent, got_entity = backend.parse(command)
            nlu_s = time.perf_counter() - t0
        row["nlu_s"], row["got_intent"], row["got_entity"] = nlu_s, got_intent, got_entity
        if intent:
            row["intent_ok"] = got_intent == intent
            row["entity_ok"] = got_entity == entity
            row["command_ok"] = row["wake_ok"] and row["intent_ok"] and row["entity_ok"]
            # NLU alone on the reference text (separates NLU errors from ASR errors)
            r_intent, r_entity = backend.parse(" ".join(reference.split()[1:]))
            row["nlu_ref_ok"] = r_intent == intent and r_entity == entity
    return row


def run_language(backend, lang, samples, args):
    """Offline: measure the audio files of a language."""
    info = backend.load(lang)
    use_nlu = backend.check_nlu()
    rows = []
    for s in samples:
        rows.append(measure(backend, read_wav(s["wav"]), s["wav"].name, s["reference"], s["intent"], s["entity"],
                            use_nlu, args.runs, warmup=True))
        log.info(f"[{lang}] {s['wav'].name}: stt {rows[-1]['stt_s'] * 1000:.0f} ms -> '{rows[-1]['hypothesis']}'")
    return info, rows


def live_line(row):
    parts = [f"heard '{row['hypothesis']}'", f"STT {row['stt_s'] * 1000:.0f} ms"]
    if "nlu_s" in row:
        parts.append(f"NLU {row['nlu_s'] * 1000:.0f} ms")
    if row["ref_words"]:
        parts.append(f"WER {row['word_errors'] / row['ref_words'] * 100:.0f}%")
    if "command_ok" in row:
        parts.append("command OK" if row["command_ok"] else f"command FAIL (got {row['got_intent']}/{row['got_entity']})")
    elif row.get("got_intent"):
        parts.append(f"-> {row['got_intent']}/{row['got_entity']}")
    return "    " + " | ".join(parts)


def running_summary(rows):
    m = aggregate(rows)
    bits = [f"n={m['samples']}"]
    if "wer" in m:
        bits.append(f"WER {m['wer'] * 100:.1f}%")
    if "command_acc" in m:
        bits.append(f"commands {m['command_acc'] * 100:.0f}%")
    last = m.get("total") or m["stt"]
    bits.append(f"median {last['median_ms']} ms, max {last['max_ms']} ms")
    return "    so far: " + " | ".join(bits)


def run_language_live(backend, lang, capture, wake_word, args):
    """Live: process each audio the ears publish as it arrives; nothing is stored.

    Guided (default): shows the phrase to say, so WER and command accuracy can be computed.
    Free (--free): processes whatever is said, latency only.
    Returns (info, rows, stopped_by_user).
    """
    info = backend.load(lang)
    use_nlu = backend.check_nlu()
    if args.free:
        items = [{"text": None, "intent": None, "entity": None}] * args.max_samples
        print(f"\n[{lang}] free mode: say anything, up to {args.max_samples} audios "
              f"(stops after {args.capture_timeout}s of silence); Ctrl+C to finish.")
    else:
        items = build_prompts(lang, wake_word, args.per_template, args.seed, ROOT / "config" / "names.json")
        print(f"\n[{lang}] {len(items)} phrases. Say each one to the ear when it appears; Ctrl+C to finish.")
    rows, stopped = [], False
    try:
        for n, item in enumerate(items, 1):
            if item["text"]:
                capture.drain()  # ignore audio that arrived before the phrase was shown
                print(f"  ({n}/{len(items)}) Say: \"{item['text']}\"", flush=True)
            else:
                print(f"  ({n}/{len(items)}) waiting for audio...", flush=True)
            got = capture.next_audio(args.capture_timeout)
            if got is None:
                print(f"    no audio in {args.capture_timeout}s" + ("" if item["text"] else ", ending this language"))
                if item["text"]:
                    continue
                break
            topic, pcm = got
            row = measure(backend, pcm, topic, item["text"], item["intent"], item["entity"], use_nlu,
                          args.runs, warmup=False)
            rows.append(row)
            print(live_line(row))
            print(running_summary(rows), flush=True)
    except KeyboardInterrupt:
        stopped = True
        print("\nStopped by user; computing the report with what was measured.")
    return info, rows, stopped


def aggregate(rows):
    """Metrics of a list of per-sample rows."""
    if not rows:
        return {}
    errs, refw = sum(r["word_errors"] for r in rows), sum(r["ref_words"] for r in rows)
    out = {"samples": len(rows), "stt": summarize([r["stt_s"] for r in rows]),
           "rtf": round(statistics.median(r["stt_s"] / r["audio_s"] for r in rows if r["audio_s"]), 3)}
    if refw:
        out.update({"wer": round(errs / refw, 4), "word_errors": errs, "ref_words": refw})
    nlu_rows = [r for r in rows if "nlu_s" in r]
    if nlu_rows:
        out["nlu"] = summarize([r["nlu_s"] for r in nlu_rows if r["wake_ok"]])
        out["total"] = summarize([r["stt_s"] + r["nlu_s"] for r in nlu_rows])
        out["wake_word_acc"] = round(sum(r["wake_ok"] for r in nlu_rows) / len(nlu_rows), 4)
        labeled = [r for r in nlu_rows if "command_ok" in r]
        if labeled:
            for key, label in (("intent_ok", "intent_acc"), ("entity_ok", "entity_acc"),
                               ("command_ok", "command_acc"), ("nlu_ref_ok", "nlu_only_acc")):
                out[label] = round(sum(r[key] for r in labeled) / len(labeled), 4)
            out["labeled_samples"] = len(labeled)
    return out


def storage_report(backend, langs, diet_models):
    """Disk space of each language (ASR + NLU model) and cumulative for 1..N languages."""
    per_lang, total = {}, 0.0
    for lang in langs:
        asr_path = backend.asr_files(lang)
        asr_mb = dir_size_mb(asr_path) if asr_path else None
        nlu_path = Path(diet_models) / lang
        nlu_mb = dir_size_mb(nlu_path) if nlu_path.is_dir() and backend.name == "vosk" else 0.0
        both = (asr_mb or 0) + nlu_mb
        total += both
        per_lang[lang] = {"asr_mb": round(asr_mb, 1) if asr_mb is not None else None,
                          "nlu_mb": round(nlu_mb, 1), "total_mb": round(both, 1), "cumulative_mb": round(total, 1)}
    return per_lang


def print_report(rep):
    langs = rep["languages"]
    print(f"\n{'=' * 78}\nHomeLAI benchmark - ASR: {rep['asr']} - device: {rep['device']} - runs: {rep['runs']}")
    print(f"Host: {rep['host']['platform']} | {rep['host']['cpus']} CPUs | Python {rep['host']['python']}")
    print(f"Languages evaluated: {len(langs)} ({', '.join(langs)}) | audio samples: {rep['overall'].get('samples', 0)}")
    print("=" * 78)
    print("\nLATENCY (ms)            median      p95      MAX     RTF   (STT = speech->text, NLU = text->intent)")
    for lang, d in langs.items():
        m = d["metrics"]
        if not m:
            continue
        print(f"  {lang} STT          {m['stt']['median_ms']:>9} {m['stt']['p95_ms']:>8} {m['stt']['max_ms']:>8} {m['rtf']:>7}")
        if "nlu" in m and m["nlu"]:
            print(f"  {lang} NLU          {m['nlu']['median_ms']:>9} {m['nlu']['p95_ms']:>8} {m['nlu']['max_ms']:>8}")
        if "total" in m:
            print(f"  {lang} TOTAL        {m['total']['median_ms']:>9} {m['total']['p95_ms']:>8} {m['total']['max_ms']:>8}")
    o = rep["overall"]
    if "total" in o:
        print(f"  ALL TOTAL (STT+NLU) {o['total']['median_ms']:>9} {o['total']['p95_ms']:>8} {o['total']['max_ms']:>8}"
              f"   <- global maximum latency: {o['total']['max_ms']} ms")
    elif o.get("stt"):
        print(f"  ALL STT             {o['stt']['median_ms']:>9} {o['stt']['p95_ms']:>8} {o['stt']['max_ms']:>8}")

    print("\nACCURACY                 WER   wake   intent  entity  command  NLU-only")
    for lang, d in list(langs.items()) + [("ALL", {"metrics": o})]:
        m = d["metrics"]
        if not m:
            continue
        f = lambda k: f"{m[k] * 100:>6.1f}%" if k in m else "      -"
        print(f"  {lang:<4}              {f('wer')} {f('wake_word_acc')} {f('intent_acc')} {f('entity_acc')}"
              f" {f('command_acc')} {f('nlu_only_acc')}")
    gate = rep.get("gate")
    if gate:
        print(f"\n  Accuracy gate (command accuracy >= {gate['min_accuracy'] * 100:.0f}%): "
              f"{'PASS' if gate['passed'] else 'FAIL'} ({gate['value'] * 100:.1f}%)")

    print("\nSTORAGE (MB)             ASR      NLU    total  cumulative   load(s)  RAM+(MB)")
    for lang, d in langs.items():
        s = d["storage"]
        print(f"  {lang:<4}              {s['asr_mb'] if s['asr_mb'] is not None else '-':>7} {s['nlu_mb']:>8} "
              f"{s['total_mb']:>8} {s['cumulative_mb']:>11} {d['info'].get('load_s', '-'):>9} {d['info'].get('rss_delta_mb', '-'):>9}")
    last = list(rep["storage"].values())[-1] if rep["storage"] else None
    if last:
        print(f"  -> {len(rep['storage'])} languages installed: {last['cumulative_mb']} MB "
              f"({last['cumulative_mb'] / len(rep['storage']):.1f} MB per language on average)")
    print()


def compare(paths):
    reps = [(Path(p).stem, json.loads(Path(p).read_text(encoding="utf8"))) for p in paths]
    print(f"\n{'':<24}" + "".join(f"{name[:18]:>20}" for name, _ in reps))

    def line(label, fn):
        cells = []
        for _, r in reps:
            try:
                cells.append(str(fn(r)))
            except (KeyError, TypeError):
                cells.append("-")
        print(f"{label:<24}" + "".join(f"{c:>20}" for c in cells))

    line("ASR", lambda r: r["asr"])
    line("device", lambda r: r["device"])
    line("languages", lambda r: len(r["languages"]))
    line("WER overall (%)", lambda r: round(r["overall"]["wer"] * 100, 1))
    for lang in sorted({l for _, r in reps for l in r["languages"]}):
        line(f"  WER {lang} (%)", lambda r, l=lang: round(r["languages"][l]["metrics"]["wer"] * 100, 1))
    line("STT median (ms)", lambda r: r["overall"]["stt"]["median_ms"])
    line("STT p95 (ms)", lambda r: r["overall"]["stt"]["p95_ms"])
    line("STT max (ms)", lambda r: r["overall"]["stt"]["max_ms"])
    line("RTF median", lambda r: r["overall"]["rtf"])
    line("total max (ms)", lambda r: r["overall"]["total"]["max_ms"])
    line("command acc (%)", lambda r: round(r["overall"]["command_acc"] * 100, 1))
    line("storage all langs (MB)", lambda r: list(r["storage"].values())[-1]["cumulative_mb"])
    line("storage / language (MB)", lambda r: round(list(r["storage"].values())[-1]["cumulative_mb"] / len(r["storage"]), 1))
    print()


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--asr", choices=["vosk", "nemo"], default="vosk")
    p.add_argument("--langs", nargs="+", help="Languages (default: all with an ASR model available)")
    p.add_argument("--audio-dir", type=Path, default=ROOT / "benchmark_audio", help="<dir>/<lang>/name.wav + .txt [+ .json]")
    p.add_argument("--tts", choices=["espeak"], help="Generate missing synthetic audio in --audio-dir")
    p.add_argument("--mqtt", action="store_true",
                   help="LIVE: measure on the fly the audio the ESP32 devices publish by MQTT (nothing is stored)")
    p.add_argument("--free", action="store_true",
                   help="With --mqtt: no phrases to say; process whatever arrives (latency only, no WER/accuracy)")
    p.add_argument("--max-samples", type=int, default=20, help="With --mqtt --free: audios per language")
    p.add_argument("--mqtt-broker", default=os.getenv("MQTT_BROKER", "homelai-pi.local"))
    p.add_argument("--mqtt-port", type=int, default=int(os.getenv("MQTT_PORT", "1883")))
    p.add_argument("--mqtt-topic", default="esp32/audio/#")
    p.add_argument("--capture-timeout", type=int, default=60, help="With --mqtt: seconds to wait for each audio")
    p.add_argument("--per-template", type=int, default=3,
                   help="Entities per phrase when generating audio / in the live guided mode (1 = about 10 phrases)")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--runs", type=int, default=None,
                   help="Repetitions of each STT measurement (default 5 after a warm-up; 1 in live mode)")
    p.add_argument("--wake-word", nargs="*", default=[], metavar="LANG=WORD",
                   help="Wake word per language, e.g. es=oreja en=computer (default: config/keyword.json)")
    p.add_argument("--no-grammar", action="store_true", help="Vosk without grammar (free decoding)")
    p.add_argument("--no-nlu", action="store_true", help="Do not call the NLU server")
    p.add_argument("--device", choices=["cpu", "cuda"], default="cpu", help="Device for --asr nemo")
    p.add_argument("--vosk-models", type=Path, default=ROOT / "models" / "vosk")
    p.add_argument("--diet-models", type=Path, default=ROOT.parent / "diet_classifier_pytorch" / "models")
    p.add_argument("--min-accuracy", type=float, default=0.85, help="Command accuracy required to PASS")
    p.add_argument("--output", type=Path, help="Save the results as JSON")
    p.add_argument("--compare", nargs="+", metavar="JSON", help="Compare result files and exit")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()
    args.wake_words = dict(w.split("=", 1) for w in args.wake_word)
    if args.runs is None:
        args.runs = 1 if args.mqtt else 5
    return args


def main():
    args = parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")
    if args.compare:
        return compare(args.compare)

    workdir = tempfile.mkdtemp(prefix="homelai_bench_")  # generated grammars: the real config/ is not touched
    backend = (VoskBackend if args.asr == "vosk" else NemoBackend)(args, workdir)
    langs = args.langs or backend.available_languages()
    if not langs:
        raise SystemExit(f"No ASR model found in {args.vosk_models} (folder names must contain -<lang>-)")

    report = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"), "asr": backend.name, "runs": args.runs,
              "device": getattr(backend, "device", "cpu"),
              "host": {"platform": platform.platform(), "machine": platform.machine(),
                       "cpus": os.cpu_count(), "python": platform.python_version()},
              "languages": {}}
    all_rows = []
    capture, stopped = None, False
    if args.mqtt:
        if args.tts:
            raise SystemExit("Use either --tts or --mqtt")
        print(f"LIVE benchmark from MQTT {args.mqtt_broker}:{args.mqtt_port} topic {args.mqtt_topic} (nothing is stored)\n"
              "WARNING: stop scripts/run.py (or use another topic) meanwhile, "
              "otherwise the assistant also executes what you say.")
        capture = MqttCapture(args.mqtt_broker, args.mqtt_port, args.mqtt_topic)
    for lang in langs:
        if stopped:
            break
        wake = args.wake_words.get(lang) or json.loads((ROOT / "config" / "keyword.json").read_text())["keyword"]
        try:
            if capture:
                info, rows, stopped = run_language_live(backend, lang, capture, wake, args)
            else:
                if args.tts:
                    synthesize_dataset(lang, args.audio_dir, wake, args.per_template, args.seed,
                                       ROOT / "config" / "names.json")
                samples = collect_samples(args.audio_dir, lang)
                if not samples:
                    log.warning(f"[{lang}] no audio in {args.audio_dir / lang}; use --tts espeak, --mqtt or add recordings")
                    continue
                info, rows = run_language(backend, lang, samples, args)
        except Exception as e:  # e.g. a model that is not available
            print(f"[{lang}] skipped: {e}")
            continue
        if not rows:
            continue
        all_rows.extend(rows)
        report["languages"][lang] = {"info": info, "metrics": aggregate(rows), "samples": rows}

    if capture:
        capture.close()
    done = list(report["languages"])
    report["storage"] = storage_report(backend, done, args.diet_models)
    for lang in done:
        report["languages"][lang]["storage"] = report["storage"][lang]
    report["overall"] = aggregate(all_rows)
    if "command_acc" in report["overall"]:
        value = report["overall"]["command_acc"]
        report["gate"] = {"min_accuracy": args.min_accuracy, "value": value, "passed": value >= args.min_accuracy}

    print_report(report)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf8")
        print(f"Results saved to {args.output}")
    shutil.rmtree(workdir, ignore_errors=True)
    if report.get("gate") and not report["gate"]["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
