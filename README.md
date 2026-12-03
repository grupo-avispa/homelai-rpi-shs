# HomeLAI-RPI

Voice-controlled home automation system using Speech-to-Text (STT) and Natural Language Processing (NLP) on Raspberry Pi.

## Overview

HomeLAI-RPI is a voice recognition service that processes audio from ESP32 devices, converts speech to text using Vosk, extracts intents using DIET classifier, and controls devices directly via the Home Assistant REST API.

## Architecture

```
ESP32 Device (wake word) → MQTT Audio → Raspberry Pi → Vosk STT → DIET NLU → Home Assistant REST API
```

### Component Flow

1. **Audio Capture**: ESP32 devices detect the wake word and publish only the voice command (without the wake word) as PCM audio data via MQTT
2. **Speech Recognition**: Vosk converts audio to text (model of the active language) using dynamically generated grammars
3. **Intent Recognition**: DIET classifier processes text to extract intents and entities
4. **Device Control**: Validated commands are sent directly to the Home Assistant REST API

## Features

- Wake word detection done on the ESP32 device: the Raspberry Pi only receives the command
- Multi-language (es, en, fr, de, it): language chosen from the Home Assistant helper `input_select.language`
- Real-time speech-to-text conversion
- Intent and entity extraction
- Multi-room support
- Dynamic grammar generation from Home Assistant device names
- Direct Home Assistant API integration (lights, plugs, covers)
- Configurable confidence threshold
- Error handling and logging
- MQTT-based audio ingestion
- Docker deployment of the assistant

## Requirements

### Hardware

- Raspberry Pi (tested on Raspberry Pi 4 - 8GB RAM)
- ESP32-S3-Korvo-2 V3
- Network connectivity (WiFi/Ethernet)

### Software

- Python 3.10+
- MQTT Broker (Mosquitto)
- DIET Classifier NLU Server (HTTP, port 8000) with a trained model per language
- Home Assistant instance
- uv (Python package manager), or Docker + Docker Compose (see [Docker](#docker))

## Installation

### 1. Install uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Or with pip:

```bash
pip install uv
```

### 2. Clone the Repository

```bash
git clone https://github.com/grupo-avispa/homelai-rpi-shs.git
cd homelai-rpi-shs
```

### 3. Install Dependencies

```bash
uv sync
```

This will create a virtual environment and install all required dependencies from `pyproject.toml`.

### 4. Download the Vosk Models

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

A language is only available if its folder is here (otherwise a switch to it is ignored and the previous language is kept). The `.zip` files are not needed after unzipping; the folders are mounted as a volume by Docker.

### 5. Set Up DIET Classifier NLU Server

Clone and set up the DIET classifier next to this repository:

```bash
cd ..
git clone https://github.com/grupo-avispa/diet_classifier.git
cd diet_classifier
uv sync
```

Generate the data, train one model per language and start the server (see that repository's README for details):

```bash
uv run scripts/generate_data.py --export ../homelai-rpi-shs/config
uv run scripts/train.py --lang all               # or --lang es en
uv run scripts/inference_fastapi.py              # serves every language found in models/
```

The server listens on port 8000 and runs on the CPU by default.

### 6. Configure MQTT Broker

Ensure Mosquitto or another MQTT broker is running. By default the service connects to `localhost:1883`; set `MQTT_BROKER` / `MQTT_PORT` in `scripts/.env` to use another one (the broker must be the same one the ESP32 or microphone publishes to).

Install Mosquitto if needed:

```bash
sudo apt update
sudo apt install mosquitto mosquitto-clients
sudo systemctl enable mosquitto
sudo systemctl start mosquitto
```

### 7. Configure Home Assistant Credentials

Copy the example environment file and fill in your Home Assistant details:

```bash
cp scripts/.env.example scripts/.env
```

Edit `scripts/.env` (`.env` is git-ignored):

```env
HA_URL=http://your-home-assistant-host:8123
HA_TOKEN=your_long_lived_access_token
HA_TIMEOUT=10
MQTT_BROKER=localhost
MQTT_PORT=1883
NLU_URL=http://localhost:8000/predict
```

To generate a long-lived access token in Home Assistant, go to your profile → Security → Long-lived access tokens.

## Docker

Only the voice assistant is dockerized. The MQTT broker (Mosquitto) and the DIET NLU server (`diet_classifier`, which has its own Dockerfile and compose) run on their own and must be reachable from this machine.

1. Have the Vosk models in `models/vosk/` (they are mounted as a volume, not copied into the image).
2. Create `scripts/.env` from `scripts/.env.example`:
   - `HA_URL`: inside a container `.local` names (mDNS) do not resolve, so use the **IP** (e.g. `http://192.168.0.82:8123`).
   - `MQTT_BROKER` / `MQTT_PORT` and `NLU_URL`: where the broker and the DIET server are. The defaults (`localhost`) work when they run on the same machine, because the container uses the host network.
3. Start it:

```bash
docker compose up -d --build
docker compose logs -f assistant
```

- `config/` is mounted, so the regenerated grammars and your edits to `names.json` are kept.
- The language is read from Home Assistant at startup and can be changed **without restarting** through the language topic (see [Language](#language)).
- `network_mode: host` needs Linux (the Raspberry Pi). On Docker Desktop remove that line from `docker-compose.yml` and set `MQTT_BROKER` and `NLU_URL` to `host.docker.internal` (or the IP).
- To move it to another machine copy the repository with `models/` and `scripts/.env` and run the same command; the image is built for that machine's architecture. Commit `uv.lock`: the Dockerfile uses it.

## Configuration

### Config Files

#### `config/grammars/<lang>.json`

One file per language (e.g. `es.json`). Generated automatically at startup from Home Assistant device friendly names. Do not edit manually — the file of the active language is overwritten each time the service starts.

#### `config/grammar_templates/<lang>.json`

Phrase patterns (`light`, `plug`, `cover`, `stop`) used to generate the grammar of each language, with the `{name}` placeholder.

#### `config/grammars_default/<lang>.json`

Optional. Fixed phrases that are always added to the grammar of the language, in addition to those generated from Home Assistant. They are merged without duplicates when `config/grammars/<lang>.json` is regenerated at startup. If the file does not exist, only the generated phrases are used.

```json
["enciende la luz del salon", "sube la persiana del salon"]
```

#### Language

The active language is read at startup from the Home Assistant helper `input_select.language` (options `español`, `english`, `deutsch`, `français`, `italiano`; `input_text.language` is still read if there is no selector; the values `es`, `español`, `english`... are all accepted). If the helper is missing or empty, the default (`es`) is used. To support a new language `xx` you need:
- A Vosk model folder in `models/vosk/` whose name contains `-xx-` (e.g. `vosk-model-small-en-us-0.15` for `en`)
- `config/grammar_templates/xx.json`
- The NLU model for `xx` (see `diet_classifier`) and the names of the entities in `config/names.json`

If the Vosk model or the grammar templates are missing, the language is ignored and the previous one is kept. The NLU server (`diet_classifier`) must have a trained model for the language; the language is sent in every request.

##### Changing the language without restarting

The same helper drives **three things**: the Vosk model + grammar, the language sent to DIET, and the language of the
spoken feedback of the ear (see [Feedback to the ear](#feedback-to-the-ear)).

1. Create the helper: *Settings → Devices & services → Helpers → Create helper → Dropdown*, name `Language`
   (entity `input_select.language`), options `español`, `english`, `deutsch`, `français` and `italiano` (only the ones you have a Vosk model and DIET model for).
2. An automation that publishes it to the language topic (with `retain`, so a restarted assistant gets it too):

```yaml
alias: Idioma del asistente
triggers:
  - trigger: state
    entity_id: input_select.language
  - trigger: homeassistant
    event: start
actions:
  - action: mqtt.publish
    metadata: {}
    data:
      evaluate_payload: false
      qos: 0
      retain: true
      topic: homelai/config/language
      payload: "{{ states('input_select.language') }}"
```

3. Optional, if you also change the language from the wake-word web page (its *Idioma* selector publishes the
   code `es` / `en` on the same topic): another automation that keeps the selector in sync.

```yaml
alias: Idioma desde la página
triggers:
  - trigger: mqtt
    topic: homelai/config/language
actions:
  - variables:
      wanted: "{{ {'es': 'español', 'en': 'english', 'de': 'deutsch', 'fr': 'français', 'it': 'italiano'}.get(trigger.payload | lower, trigger.payload) }}"
  - condition: template
    value_template: "{{ wanted in state_attr('input_select.language', 'options') }}"
  - action: input_select.select_option
    target:
      entity_id: input_select.language
    data:
      option: "{{ wanted }}"
```

   It does not loop: selecting the option that is already selected changes nothing, so the first automation does not fire again.

(The wake word works the same way, with a dropdown `input_select.wake_up_word` published to `esp32/config/salon/wakeword`; see `GUIA_HA.md` of the wake-word trainer.)

When the topic receives a different language the assistant: normalizes it (`español`, `Spanish`, `es` → `es`), checks that the
Vosk model and the grammar templates exist (otherwise it keeps the current language), regenerates the grammar, loads the
new Vosk model, switches DIET to that language (`valid_entities` included) and **tells the ears**. If anything fails the
previous language stays. The topic is configurable with `MQTT_LANGUAGE_TOPIC`... see `scripts/.env.example`.

#### `config/names.json`

Catalog of zones (`sala`), devices (`dispositivo`) and modes (`modo`) with their names in every language. The key is the suffix of the Home Assistant entity (`switch.light_<id>`, `cover.<id>`, `switch.plug_<id>`, `automation.mode_<id>`), so a spoken name (e.g. "kitchen") is resolved to the entity to control (`cocina`):

```json
{"sala": {"cocina": {"ha": true, "names": {"es": ["cocina"], "en": ["kitchen"], "fr": ["cuisine"]}}}}
```

Entities found in Home Assistant that are not in the catalog are used with their friendly name in every language (a warning is logged). **Generated** by `diet_classifier` (`scripts/generate_data.py --export ../homelai-rpi-shs/config`); that repo's `scripts/sync_ha.py` keeps it in sync with Home Assistant, and the NLU models must be retrained when it changes.

#### `config/valid_entities/<lang>.json`

Names accepted as entities in each language (`sala`, `dispositivo`, `modo`). **Generated** together with `names.json`; at startup they are replaced by the zones, devices and modes that actually exist in Home Assistant.

#### `config/valid_intents.json`

Intents grouped by the entity they need (`sala`, `dispositivo`, `modo`). Shared by all languages.

### Application Configuration

Edit `src/homelai_rpi/config/config.py` to modify system parameters:

```python
@dataclass
class Config:
    LANGUAGE: str = "es"              # overridden by Home Assistant input_select.language
    VOSK_MODELS_DIR: str = "models/vosk"            # VOSK_MODEL_PATH resolves to the model of LANGUAGE
    GRAMMARS_DIR: str = "config/grammars"           # GRAMMARS_PATH -> <LANGUAGE>.json
    GRAMMAR_TEMPLATES_DIR: str = "config/grammar_templates"
    GRAMMARS_DEFAULT_DIR: str = "config/grammars_default"   # GRAMMARS_DEFAULT_PATH -> <LANGUAGE>.json (optional)
    NLU_URL: str = None               # env NLU_URL, default "http://localhost:8000/predict"
    MQTT_BROKER: str = None           # env MQTT_BROKER, default "localhost"
    MQTT_PORT: int = None             # env MQTT_PORT, default 1883
    MIN_CONFIDENCE: float = 0.6
    SAMPLE_RATE: int = 16000
```

### Environment variables

`HomeAssistantConfig` and `Config` read these from the environment (set them in `scripts/.env`):

| Variable      | Default                         | Description                                   |
|---------------|---------------------------------|-----------------------------------------------|
| `HA_URL`      | `http://homelai-pi.local:8123`  | Home Assistant base URL                       |
| `HA_TOKEN`    | *(required)*                    | Long-lived access token                       |
| `HA_TIMEOUT`  | `10`                            | Request timeout in seconds                    |
| `MQTT_BROKER` | `localhost`                     | MQTT broker the audio is published to         |
| `MQTT_PORT`   | `1883`                          | MQTT broker port                              |
| `NLU_URL`     | `http://localhost:8000/predict` | DIET classifier endpoint                      |

### Home Assistant helpers and entities

- `input_select.language` (optional): language (`es`, `español`, `english`...), read at startup. To apply a change without restarting, publish it to `homelai/config/language` with an automation (see [Language](#language)).
- Entities follow the convention `switch.light_<id>`, `cover.<id>`, `switch.plug_<id>` and `automation.mode_<id>`, where `<id>` is the key in `config/names.json`.

## Usage

### Start the DIET Classifier Server

```bash
cd ../diet_classifier
uv run scripts/inference_fastapi.py              # every language in models/ (or --langs es en)
```

### Start the HomeLAI Service

In a new terminal, from the repository root:

```bash
cd scripts
uv run ./run.py
```

On startup the service will:
1. Read the language (`input_select.language`) from Home Assistant
2. Fetch all lights (`switch.light_*`), plugs (`switch.plug_*`), and covers (`cover.*`) from Home Assistant
3. Generate `config/grammars/<lang>.json` from their friendly names
4. Load the Vosk model of that language and connect to the MQTT broker and start listening for audio

### Wake Word

The wake word is detected on the ESP32 device, not on the Raspberry Pi. To change it, change it in the device. The audio that reaches `esp32/audio/<room>` must contain only the command, without the wake word, because the grammar and the NLU do not expect it.

### MQTT Topics

#### Subscribed Topics

- `esp32/audio/<room>` and `esp32/comando/<room>`: PCM audio data (16 kHz, 16-bit, mono) from the ears. The second one is the
  default topic of the `ears_s31Korvo_wakeup_hot` firmware; the list is `MQTT_AUDIO_EXTRA_TOPICS`.
- `homelai/config/language`: the language (the content of `input_select.language`); see [Language](#language).

#### Published Topics

- `homelai/error`: Publishes error messages
- `esp32/config/<room>/audio`: spoken feedback and language for the ear (see below).

### Feedback to the ear

After processing a command the assistant tells the ear what to say, so the user knows whether it worked:

| Result | Event | Phrase (es / en) |
|---|---|---|
| The command was executed | `hecho` | «Hecho» / «Done» |
| Nothing recognized, no intent, or no target at all | `no_entendido` | «No te he entendido» / «I didn't understand» |
| Understood, but not possible: Home Assistant failed, or the zone/device you named does not exist (e.g. «la luz de la cocina» with no kitchen) | `no_he_podido` | «No he podido» / «I couldn't do that» |
| Unexpected failure | `error` | «Ha ocurrido un error» / «Something went wrong» |

It is a message on `esp32/config/<room>/audio` (`<room>` = the last segment of the topic the audio arrived on):

```json
{"reproducir": "hecho", "idioma": "es"}
```

`idioma` is the current language of the assistant: the ear stores it, so the phrases it says by itself («Dime» when it
hears the wake word, «Listo», «No te he oído»...) are in the same language. The assistant also sends `{"idioma": "es"}`
alone when it connects, and whenever the language changes, to the rooms in `FEEDBACK_ROOMS` plus every room that has sent
audio. The phrases are recorded audio in the ear's flash (`ears_s31Korvo_wakeup_hot/audio/`); the assistant only sends event
names. An ear that does not know the topic or the event simply ignores it. Disable it with `FEEDBACK_ENABLED=false`.

`homelai_rpi/feedback.py` has no MQTT or Vosk dependencies; its tests run with `python tests/test_feedback.py`.

### Supported Intents

| Intent              | Action                              |
|---------------------|-------------------------------------|
| `encender_luz`      | Turn on a light switch              |
| `apagar_luz`        | Turn off a light switch             |
| `activar_enchufe`   | Turn on a plug                      |
| `desactivar_enchufe`| Turn off a plug                     |
| `subir_persiana`    | Open/raise a cover (blind)          |
| `bajar_persiana`    | Close/lower a cover (blind)         |
| `parar_persiana`    | Stop a cover                        |

### Voice Command Format

```
<command>
```

The wake word is handled by the ESP32 device, so the audio only contains the command. Examples:
- "enciende la luz del salon"
- "apaga la luz del dormitorio"
- "sube la persiana del salon"
- "activa el enchufe del garaje"
- "para la persiana"

## DIET Classifier NLU

### About DIET Classifier

This project uses [DIET Classifier PyTorch](https://github.com/grupo-avispa/diet_classifier.git), a lightweight PyTorch implementation of the DIET (Dual Intent and Entity Transformer) architecture for intent classification and entity recognition. Communication uses HTTP (`POST /predict`).

### Training Data

There is one model per language. The training examples are generated in `diet_classifier` from phrase templates (`data/templates/<lang>.yml`) and the catalog of zones, devices and modes (`data/names.json`), so that adding a device does not require writing examples by hand:

```yaml
nlu:
- intent: encender_luz
  examples: |
    - turn on the light in the [{sala}](sala)
    - switch on the [{sala}](sala) light
```

### Training the Models

```bash
cd ../diet_classifier
uv run scripts/generate_data.py --export ../homelai-rpi-shs/config
uv run scripts/train.py --lang all
```

The trained models are saved to `diet_classifier/models/<lang>/` (they are not versioned in git).

### Validation

```bash
uv run scripts/validation.py --lang en
```

## Code Structure

### Main Application (`scripts/run.py`)

- **VoiceAssistant**: Main coordinator that orchestrates the pipeline
- **`_sync_from_home_assistant()`**: Loads the language from the HA helper at startup
- **`_update_grammars()`**: Fetches HA device names and regenerates the grammars of the active language at startup, adding the phrases of `config/grammars_default/<lang>.json` if present
- **MQTT handling**: Subscribes to audio topics, routes commands to Home Assistant
- **Audio processing**: Coordinates STT and NLU processing

### Modules

#### `src/homelai_rpi/ha_api/ha_api.py`

Home Assistant REST API client:
- **HomeAssistantManager**: HTTP client for HA API
- **`get_switches()`** / **`get_covers()`**: Query HA entities by prefix
- **`control_switch()`**: Turn lights and plugs on/off
- **`control_cover()`**: Raise, lower, or stop covers

#### `src/homelai_rpi/vosk/vosk_recognizer.py`

- **VoskRecognizer**: Manages Vosk model and recognition
- **`recognize()`**: Converts PCM audio to text using grammar constraints

#### `src/homelai_rpi/diet/diet_client.py`

- **DIETClient**: HTTP client for DIET classifier (`POST /predict`)
- **`parse()`**: Sends text and receives intent/entity predictions
- **`is_valid_entity()`** / **`is_room_intent()`**: Validates results against config

#### `src/homelai_rpi/config/config.py`

- **Config**: Main configuration dataclass
- **HomeAssistantConfig**: HA credentials loaded from environment variables
- **logger**: Centralized logging configuration

## Project Structure

```
homelai-rpi/
├── config/
│   ├── grammars/<lang>.json # Auto-generated from HA device names, one per language
│   ├── grammar_templates/   # Phrase patterns per language
│   ├── grammars_default/    # Fixed phrases per language, merged into the grammar (optional)
│   ├── names.json           # Entity names per language (generated)
│   ├── valid_entities/      # Valid entity names per language (generated)
│   └── valid_intents.json
├── models/
│   └── vosk/               # Vosk speech models
├── scripts/
│   ├── .env.example         # Template for the environment variables (copy to .env)
│   ├── benchmark.py         # Latency / WER / storage benchmark per language
│   └── run.py              # Main application entry point
├── benchmark/phrases.json   # Labeled phrases (intent) used to generate benchmark audio
├── Dockerfile               # Assistant image
├── docker-compose.yml       # Assistant service
└── src/
    └── homelai_rpi/
        ├── config/          # Configuration module
        ├── grammar.py       # Vosk grammar generation
        ├── entities.py      # Catalog of zones/devices/modes per language (names.json)
        ├── text.py          # Text helpers
        ├── diet/            # DIET HTTP client
        ├── ha_api/          # Home Assistant REST API client
        └── vosk/            # Vosk recognizer module
```

## Benchmark

`scripts/benchmark.py` measures, per language and for all of them together:

- **Latency** of each stage (STT and NLU) and of the whole pipeline: median, p95 and the **maximum** (worst case), plus the STT real-time factor (RTF).
- **Accuracy**: ASR **WER** (total word errors / total reference words) and the command accuracy end to end (intent + entity), with the NLU alone on the reference text to tell NLU errors from ASR errors. The run **PASSES or FAILS** against `--min-accuracy` (default 85%).
- **Storage** needed to install 1..N languages (Vosk model + NLU model), the number of languages, the load time and the RAM added by each one.

Run it on the target hardware (the Raspberry Pi) with the NLU server running:

```bash
# Synthetic audio (needs espeak-ng)
uv run scripts/benchmark.py --tts espeak --output vosk.json

# LIVE from the ESP32 ears over MQTT: it shows a phrase, you say it, and it is measured as it arrives
uv run scripts/benchmark.py --mqtt --per-template 1
uv run scripts/benchmark.py --mqtt --free --langs es          # say anything: latency only

# Your own recordings: benchmark_audio/<lang>/name.wav + name.txt (+ name.json with the expected intent/entity)
uv run scripts/benchmark.py --audio-dir benchmark_audio --langs es en --runs 10

# Vosk without grammar (free decoding) for a fair ASR comparison, and NeMo (smarthome_stt) ASR
uv run scripts/benchmark.py --no-grammar --output vosk_free.json
uv run scripts/benchmark.py --asr nemo --output nemo.json     # needs nemo_toolkit; ASR only
uv run scripts/benchmark.py --compare vosk.json vosk_free.json nemo.json
```

With `--mqtt` the benchmark is **live and nothing is stored**: it subscribes to `esp32/audio/#` (`--mqtt-broker`, `--mqtt-port`, `--mqtt-topic`) and processes in memory each audio message as soon as it arrives. After each audio it prints what was heard, STT/NLU times, WER and whether the command was right, plus a running summary; the final report appears at the end (or on `Ctrl+C`). By default it shows the phrase to say (about 10 per language with `--per-template 1`), which gives WER and command accuracy; with `--free` it processes whatever is said and reports latency only. Each phrase waits `--capture-timeout` seconds. **Stop `scripts/run.py` meanwhile**, or the assistant also executes what you say. The latency is the processing time (STT + NLU) of each audio; it does not include the time the ear waits to detect the end of speech, nor the MQTT transfer.

The WAV files must be 16-bit PCM (`ffmpeg -i in.wav -ar 16000 -ac 1 -c:a pcm_s16le out.wav`). Synthetic speech is cleaner than a real microphone, so its WER is optimistic: use recordings for the final numbers. The benchmark writes its grammars to a temporary folder and does not touch `config/`.

Typical processing times on Raspberry Pi 4 (run the benchmark for your own numbers):

- STT (Vosk): 100-400ms
- NLU (DIET): 10-50ms
- HA API call: 50-200ms

## Logging

Log format:
```
2025-11-26 10:30:45 - __main__ - INFO - Command: enciende la luz del salon
2025-11-26 10:30:45 - __main__ - INFO - STT completed in 123.32 ms
2025-11-26 10:30:45 - __main__ - INFO - Intent: encender_luz, Confidence: 0.89
2025-11-26 10:30:45 - __main__ - INFO - NLU processing completed in 15.20 ms
```

## Troubleshooting

### Vosk Model Not Found

Ensure `models/vosk/` contains a model folder for the active language (its name must contain `-<lang>-`, e.g. `vosk-model-small-es-0.42`).

### DIET Classifier Connection Error

Verify DIET server is running on port 8000:

```bash
curl -s http://localhost:8000/predict -d '{"text": "enciende la luz"}' -H 'Content-Type: application/json'
```

### Home Assistant Connection Error

Check that `HA_URL` and `HA_TOKEN` are correctly set in `scripts/.env`:

```bash
curl -s -H "Authorization: Bearer $HA_TOKEN" $HA_URL/api/
```

Verify the token is a valid long-lived access token and that the HA instance is reachable from the Raspberry Pi.

### Grammar Not Updating

If `config/grammars/<lang>.json` is not being updated with your HA devices, check:
- HA connection and token are valid
- Devices follow the expected entity ID prefixes: `switch.light_*`, `switch.plug_*`, `cover.*`

### Low Confidence Scores

- Add more phrasings to `diet_classifier/data/templates/<lang>.yml`
- Regenerate and retrain: `cd diet_classifier && uv run scripts/generate_data.py && uv run scripts/train.py --lang <lang>`
- Adjust `MIN_CONFIDENCE` threshold in configuration
- Improve audio quality from ESP32 devices

### MQTT Connection Issues

```bash
systemctl status mosquitto
mosquitto_sub -h localhost -t "esp32/audio/#"
```

The service and the device that publishes the audio must use the **same broker**: check `MQTT_BROKER` in `scripts/.env`. The service only publishes on `homelai/error` when something fails; a command that works is only logged and sent to Home Assistant.

### Vosk Ignores Words (accents, names)

Vosk logs `Ignoring word missing in vocabulary: '...'` when a grammar phrase has a word that is not in the model (for example a technical Home Assistant friendly name). Give the entity a proper name in `config/names.json` (see [Adding New Devices](#adding-new-devices)).

## Adding New Devices

1. Add the device to Home Assistant — it will be picked up automatically on next service start if it follows the `switch.light_*`, `switch.plug_*`, `cover.*` or `automation.mode_*` naming convention
2. To have it understood in every language, in `diet_classifier`: run `scripts/sync_ha.py`, translate the new entry in `data/names.json`, then `scripts/generate_data.py --export ../homelai-rpi-shs/config` and retrain (`scripts/train.py --lang all`)
3. Without that step it still works, using its Home Assistant friendly name, but the NLU model may not recognize it

## Related Projects

- [DIET Classifier PyTorch](https://github.com/grupo-avispa/diet_classifier.git) - NLU model for intent and entity recognition

## License

This project is licensed under the MIT License - see the LICENSE file for details.
