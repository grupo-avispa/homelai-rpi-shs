# HomeLAI-RPI: Vosk speech-to-text

Speech-to-text with [Vosk](https://alphacephei.com/vosk/) for HomeLAI, served over the
[Wyoming protocol](https://github.com/OHF-Voice/wyoming). Home Assistant, and the
HomeLAI stack (the `homelai-stack` repository) that runs it, add it like any
other Wyoming speech-to-text server (Whisper, wyoming-vosk, speech-to-phrase...).

What it adds to plain Vosk: it limits recognition to the commands that make sense in this
home. Their phrases are built from per-language templates and the names of the Home Assistant
entities (`switch.light_*`, `switch.plug_*`, `cover.*`), translated through a names catalog
shared with the DIET classifier. They are rebuilt when the entities change.

The MQTT application this repository used to be (ESP32 ear → MQTT → Vosk → DIET → Home
Assistant) is now an example of the same library: [`examples/mqtt/`](examples/mqtt/).

## Overview

```
                          Wyoming (tcp 10300)
Home Assistant Assist ──── transcribe + audio ───▶ homelai-wyoming-vosk ──▶ Vosk model of the language
   pipeline           ◀──────── transcript ──────        │                    + grammar
                                                          │ every 5 min: /api/states
                                                          ▼
                                                   Home Assistant entity names
                                                   + config/names.json + templates
```

1. Home Assistant sends `transcribe` with the pipeline's language, then the audio
   (`audio-start`, `audio-chunk`..., `audio-stop`). Any rate, width and channels: the server
   converts to 16 kHz mono 16-bit.
2. Vosk decodes each chunk as it arrives, with the model of that language and its grammar.
3. At `audio-stop` the server answers `transcript` with the text and the language. What to do
   with it is up to the pipeline's conversation agent.

| Path | What |
|---|---|
| `src/homelai_rpi/wyoming_stt/` | The Wyoming server (`homelai-wyoming-vosk`) |
| `src/homelai_rpi/` | The library: config, grammar, names catalog, Vosk, Home Assistant and DIET clients |
| `config/` | Grammar templates, default phrases, names catalog, DIET entity and intent lists |
| `models/vosk/` | The Vosk models (not in git) |
| `examples/mqtt/` | The MQTT example application, with its own README, `.env` and compose file |
| `scripts/` | `benchmark.py` (latency, WER, storage per language), `dict.py` (is a word in the model?) |
| `tests/` | Plain Python tests: `python tests/<file>.py` |
| `Dockerfile` | Targets `wyoming` (default) and `mqtt` |
| `docker-compose.yml` | The Wyoming server on its own |

## Installation

Python 3.10 or later and [uv](https://docs.astral.sh/uv/) (`curl -LsSf https://astral.sh/uv/install.sh | sh`):

```bash
git clone https://github.com/grupo-avispa/homelai-rpi-shs.git
cd homelai-rpi-shs
uv sync                      # uv sync --extra mqtt for the MQTT example
```

### Download the Vosk models

Download the Vosk model of every language you will use and place it in `models/vosk`. The folder name must contain the language code (`-es-`, `-en-`, `-de-`...). The small models (40-50 MB each) are enough:

```bash
cd models/vosk
# Spanish, English, German, French, Italian: take only the ones you need
wget https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip    && unzip vosk-model-small-es-0.42.zip
wget https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip && unzip vosk-model-small-en-us-0.15.zip
wget https://alphacephei.com/vosk/models/vosk-model-small-de-0.15.zip    && unzip vosk-model-small-de-0.15.zip
wget https://alphacephei.com/vosk/models/vosk-model-small-fr-0.22.zip    && unzip vosk-model-small-fr-0.22.zip
wget https://alphacephei.com/vosk/models/vosk-model-small-it-0.22.zip    && unzip vosk-model-small-it-0.22.zip
rm -f *.zip
cd ../..
```

A language is available only if its folder is here. With several models of one language, the last by name is used. The `.zip` files are not needed after unzipping; the folders are mounted as a volume by Docker.

## Run the Wyoming server

```bash
uv run homelai-wyoming-vosk --hass-url http://127.0.0.1:8123
```

with the Home Assistant token in the environment (`HA_TOKEN=...`) or in a file
(`--hass-token-file`). It listens on `tcp://0.0.0.0:10300`. Then in Home Assistant:
*Settings → Devices & services → Add integration → Wyoming Protocol*, with this machine's host
and port 10300. Its speech-to-text entity can be chosen in any Assist pipeline whose language
has a model here.

| Option | Default | What |
|---|---|---|
| `--uri` | `tcp://0.0.0.0:10300` | Where to listen (`tcp://` or `unix://`) |
| `--models-dir` | `models/vosk` | Vosk models, one `vosk-model-*-<lang>-*` folder each |
| `--config-dir` | `config` | `names.json`, `grammar_templates/`, `grammars_default/` |
| `--language` | `es` (env `VOSK_LANGUAGE`) | Language when the client names none, or one without a model. Loaded at start |
| `--preload-language` | | Also load this language at start; repeatable. Others load on first use |
| `--hass-url` | env `HA_URL`, else `http://127.0.0.1:8123` | Home Assistant, to read the entity names |
| `--hass-token-file` | env `HA_TOKEN_FILE` | File with the token, read again until it works. `HA_TOKEN` (env only, so it doesn't show in `ps`) takes precedence |
| `--hass-timeout` | `10` (env `HA_TIMEOUT`) | Seconds to wait for Home Assistant |
| `--refresh-seconds` | `300` | Read the names again this often. While they have never been read, every 30 s |
| `--no-grammar` | | Recognize any sentence; never read names |
| `--zeroconf [NAME]` | off (`homelai-vosk`) | Announce the server over mDNS, so Home Assistant discovers it |
| `--debug` | | Debug logs, the phrases of each grammar included |

### The grammar

For each language whose model is loaded, the server reads `/api/states` from Home Assistant and
builds the phrases from:

- the templates of the language, `config/grammar_templates/<lang>.json`;
- the names of the entities `switch.light_<id>` and `cover.<id>` (zones) and
  `switch.plug_<id>` (devices), in that language, from `config/names.json`. An entity that is not
  in the catalog is called by its friendly name in every language (a warning is logged);
- the fixed phrases of `config/grammars_default/<lang>.json`, if there is one.

It reads the names again every `--refresh-seconds` and, if they changed, rebuilds the grammars;
the next transcription uses them. If Home Assistant can't be reached, the last grammar stays.

Vosk recognizes **any sentence** (no grammar) while there is no token, until the names have been
read once, for a language without grammar templates, and with `--no-grammar`. Each change of
state is logged once.

With a grammar, Vosk always answers with one of its phrases (or nothing): it is accurate for
those commands, but anything else is heard as the closest command.

### Docker

```bash
cp .env.example .env         # HA_URL, HA_TOKEN, VOSK_LANGUAGE
docker compose up -d --build
docker compose logs -f stt
```

The image is the default target of the `Dockerfile` (`docker build -t homelai/vosk-wyoming .`).
Its entrypoint is the server, so a compose `command:` is just the options. `models/` is mounted
at `/app/models` and `config/` at `/app/config`; Home Assistant on the same machine is
`http://host.docker.internal:8123`.

### In the HomeLAI stack

The stack's `compose.yaml` runs Wyoming servers on `127.0.0.1` ports, and its `homelai_stack`
integration adds every server listed in `HOMELAI_WYOMING_SERVERS` that answers, then builds the
HomeLAI pipeline from them. It also writes a Home Assistant token for the voice servers to
`${HOMELAI_DATA}/secrets/hass-token`, which this server reads with `--hass-token-file`. A
service for it looks like this (port 10303 is free in the stack today):

```yaml
  homelai-vosk:
    profiles: [homelai-vosk]
    image: ${HOMELAI_VOSK_IMAGE:-homelai/vosk-wyoming}:${HOMELAI_VOSK_TAG:?}
    pull_policy: missing
    restart: unless-stopped
    command: >-
      --language ${HOMELAI_VOSK_LANGUAGE:-es}
      --hass-url http://host.docker.internal:8123
      --hass-token-file /secrets/hass-token
    extra_hosts:
      - host.docker.internal:host-gateway   # Core is on the host network
    ports:
      - 127.0.0.1:10303:10300
    volumes:
      - ${HOMELAI_DATA:-/var/lib/homelai}/voice/homelai-vosk:/app/models/vosk:ro
      - ${HOMELAI_DATA:-/var/lib/homelai}/secrets:/secrets:ro
```

plus `127.0.0.1:10303` in the Core service's `HOMELAI_WYOMING_SERVERS`. The models go in
`${HOMELAI_DATA}/voice/homelai-vosk/` (preloaded on devices; the server downloads nothing). The
token file is root-only; the image runs as root. Its token belongs to an admin user, more than
this server needs (it only reads `/api/states`).

## Configuration

### Config Files

#### `config/grammar_templates/<lang>.json`

Phrase patterns (`light`, `plug`, `cover`, `stop`) used to generate the grammar of each language, with the `{name}` placeholder.

#### `config/grammars_default/<lang>.json`

Optional. Fixed phrases that are always added to the grammar of the language, in addition to those generated from Home Assistant. They are merged without duplicates when `config/grammars/<lang>.json` is regenerated at startup. If the file does not exist, only the generated phrases are used.

```json
["enciende la luz del salon", "sube la persiana del salon"]
```

#### `config/names.json`

Catalog of zones (`sala`), devices (`dispositivo`) and modes (`modo`) with their names in every language. The key is the suffix of the Home Assistant entity (`switch.light_<id>`, `cover.<id>`, `switch.plug_<id>`, `automation.mode_<id>`), so a spoken name (e.g. "kitchen") is resolved to the entity to control (`cocina`):

```json
{"sala": {"cocina": {"ha": true, "names": {"es": ["cocina"], "en": ["kitchen"], "fr": ["cuisine"]}}}}
```

Entities found in Home Assistant that are not in the catalog are used with their friendly name in every language (a warning is logged). **Generated** by `diet_classifier` (`scripts/generate_data.py --export ../homelai-rpi-shs/config`); that repo's `scripts/sync_ha.py` keeps it in sync with Home Assistant, and the NLU models must be retrained when it changes.

#### `config/valid_entities/<lang>.json`

Names accepted as entities in each language (`sala`, `dispositivo`, `modo`). **Generated** together with `names.json`. Used by DIET in the MQTT example, which replaces them at startup with the zones, devices and modes that exist in Home Assistant.

#### `config/valid_intents.json`

Intents grouped by the entity they need (`sala`, `dispositivo`, `modo`). Shared by all languages.

### Languages

To support a new language `xx`:
- A Vosk model folder in `models/vosk/` whose name contains `-xx-` (e.g. `vosk-model-small-en-us-0.15` for `en`)
- `config/grammar_templates/xx.json` (without it, any sentence)
- The names of the entities in `xx` in `config/names.json` (without them, the friendly names)

`config/grammars/<lang>.json` is written only by the MQTT example; the Wyoming server keeps its
grammars in memory (`--debug` logs them).

## Benchmark

`scripts/benchmark.py` measures, per language and for all of them together:

- **Latency** of each stage (STT and NLU) and of the whole pipeline: median, p95 and the **maximum** (worst case), plus the STT real-time factor (RTF).
- **Accuracy**: ASR **WER** (total word errors / total reference words) and the command accuracy end to end (intent + entity), with the NLU alone on the reference text to tell NLU errors from ASR errors. The run **PASSES or FAILS** against `--min-accuracy` (default 85%).
- **Storage** needed to install 1..N languages (Vosk model + NLU model), the number of languages, the load time and the RAM added by each one.

It uses the same library as the server, plus the DIET NLU (see the [MQTT example](examples/mqtt/README.md)). Run it on the target hardware (the Raspberry Pi) with the NLU server running:

```bash
# Synthetic audio (needs espeak-ng)
uv run scripts/benchmark.py --tts espeak --output vosk.json

# LIVE from the ESP32 ears over MQTT: it shows a phrase, you say it, and it is measured as it arrives
uv run --extra mqtt scripts/benchmark.py --mqtt --per-template 1
uv run --extra mqtt scripts/benchmark.py --mqtt --free --langs es          # say anything: latency only

# Your own recordings: benchmark_audio/<lang>/name.wav + name.txt (+ name.json with the expected intent/entity)
uv run scripts/benchmark.py --audio-dir benchmark_audio --langs es en --runs 10

# Vosk without grammar (free decoding) for a fair ASR comparison, and NeMo (smarthome_stt) ASR
uv run scripts/benchmark.py --no-grammar --output vosk_free.json
uv run scripts/benchmark.py --asr nemo --output nemo.json     # needs nemo_toolkit; ASR only
uv run scripts/benchmark.py --compare vosk.json vosk_free.json nemo.json
```

With `--mqtt` the benchmark is **live and nothing is stored**: it subscribes to `esp32/audio/#` (`--mqtt-broker`, `--mqtt-port`, `--mqtt-topic`) and processes in memory each audio message as soon as it arrives. After each audio it prints what was heard, STT/NLU times, WER and whether the command was right, plus a running summary; the final report appears at the end (or on `Ctrl+C`). By default it shows the phrase to say (about 10 per language with `--per-template 1`), which gives WER and command accuracy; with `--free` it processes whatever is said and reports latency only. Each phrase waits `--capture-timeout` seconds. **Stop the MQTT example (`examples/mqtt/run.py`) meanwhile**, or the assistant also executes what you say. The latency is the processing time (STT + NLU) of each audio; it does not include the time the ear waits to detect the end of speech, nor the MQTT transfer.

The WAV files must be 16-bit PCM (`ffmpeg -i in.wav -ar 16000 -ac 1 -c:a pcm_s16le out.wav`). Synthetic speech is cleaner than a real microphone, so its WER is optimistic: use recordings for the final numbers. The benchmark writes its grammars to a temporary folder and does not touch `config/`.

Typical processing times on Raspberry Pi 4 (run the benchmark for your own numbers):

- STT (Vosk): 100-400ms
- NLU (DIET): 10-50ms
- HA API call: 50-200ms

## Tests

No network, no Home Assistant; the server tests use the real Vosk model too if there is one in
`models/vosk/`:

```bash
uv run --extra mqtt python tests/test_wyoming_stt.py
uv run --extra mqtt python tests/test_feedback.py
uv run --extra mqtt python tests/test_run_logic.py
```

## Troubleshooting

### Vosk Model Not Found

The server exits at start with the folder it looked in and the languages it found. The model
folder's name must contain `-<lang>-`, e.g. `vosk-model-small-es-0.42`.

### Home Assistant Connection Error

The server logs `Could not read the names from Home Assistant at ...` and keeps going (any
sentence, or the last grammar). Check the URL and the token from the same machine or container:

```bash
curl -s -H "Authorization: Bearer $HA_TOKEN" $HA_URL/api/
```

Inside a container `.local` names do not resolve: use the IP, or `host.docker.internal` for
Home Assistant on the same machine.

### Grammar Not Updating

Look for `Grammar of <lang>: N phrases` in the log. If it is missing, check:
- the token and the connection (above);
- that the devices follow the entity ID prefixes: `switch.light_*`, `switch.plug_*`, `cover.*`;
- that `config/grammar_templates/<lang>.json` exists.

A change in Home Assistant reaches the grammar after at most `--refresh-seconds`.

### Vosk Ignores Words (accents, names)

Vosk logs `Ignoring word missing in vocabulary: '...'` when a grammar phrase has a word that is not in the model (for example a technical Home Assistant friendly name). Give the entity a proper name in `config/names.json` (see [Adding New Devices](#adding-new-devices)).

## Adding New Devices

1. Add the device to Home Assistant. If it follows the `switch.light_*`, `switch.plug_*` or `cover.*` naming convention, the server adds it to the grammar at its next refresh
2. To have it named in every language, in `diet_classifier`: run `scripts/sync_ha.py`, translate the new entry in `data/names.json`, then `scripts/generate_data.py --export ../homelai-rpi-shs/config` (and retrain DIET for the MQTT example: `scripts/train.py --lang all`)
3. Without that step it still works, using its Home Assistant friendly name

## Related Projects

- [Wyoming protocol](https://github.com/OHF-Voice/wyoming) - the protocol Home Assistant talks to voice servers with
- [DIET Classifier PyTorch](https://github.com/grupo-avispa/diet_classifier.git) - NLU model for intent and entity recognition (MQTT example)

## License

This project is licensed under the MIT License - see the LICENSE file for details.
