# MQTT example: voice commands over MQTT

The application this repository used to be, kept as an example of the `homelai_rpi`
library (the same way the ears' firmware keeps its MQTT application in
`examples/mqtt`). For the HomeLAI stack, use the Wyoming server instead: see the
[main README](../../README.md).

It receives the voice command of the ESP32 ears over MQTT, transcribes it with Vosk
(with the same grammar the Wyoming server builds), extracts the intent with the DIET
classifier and calls the Home Assistant REST API itself. It also tells the ear what
to say afterwards.

| File | What |
|---|---|
| `run.py` | The application: MQTT, Vosk, DIET, Home Assistant, language switch |
| `feedback.py` | What the ear says after a command (`esp32/config/<room>/audio`) |
| `.env.example` | Its settings: copy to `.env` |
| `compose.yaml` | Runs it in Docker (the `mqtt` target of the repository's `Dockerfile`) |

The tests are in the repository's `tests/`: `test_feedback.py` and `test_run_logic.py`.

## Architecture

```
ESP32 Device (wake word) → MQTT Audio → Raspberry Pi → Vosk STT → DIET NLU → Home Assistant REST API
```

### Component Flow

1. **Audio Capture**: ESP32 devices detect the wake word and publish only the voice command (without the wake word) as PCM audio data via MQTT
2. **Speech Recognition**: Vosk converts audio to text (model of the active language) using dynamically generated grammars
3. **Intent Recognition**: DIET classifier processes text to extract intents and entities
4. **Device Control**: Validated commands are sent directly to the Home Assistant REST API

## Requirements

- An ESP32 ear with the MQTT firmware (`esp-idf-project/orejas/examples/mqtt`)
- An MQTT broker (Mosquitto)
- The DIET classifier NLU server (HTTP, port 8000) with a trained model per language
- Home Assistant, with a long-lived access token
- The Vosk models in `models/vosk/` and the files in `config/` (see the [main README](../../README.md))

## Installation

From the repository root, with the `mqtt` extra (it adds `paho-mqtt`):

```bash
uv sync --extra mqtt
```

Download the Vosk models as the [main README](../../README.md#download-the-vosk-models) says.

### Set Up DIET Classifier NLU Server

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

### Configure MQTT Broker

Ensure Mosquitto or another MQTT broker is running. By default the service connects to `localhost:1883`; set `MQTT_BROKER` / `MQTT_PORT` in `examples/mqtt/.env` to use another one (the broker must be the same one the ESP32 or microphone publishes to).

Install Mosquitto if needed:

```bash
sudo apt update
sudo apt install mosquitto mosquitto-clients
sudo systemctl enable mosquitto
sudo systemctl start mosquitto
```

### Configure Home Assistant Credentials

Copy the example environment file and fill in your Home Assistant details:

```bash
cp examples/mqtt/.env.example examples/mqtt/.env
```

Edit `examples/mqtt/.env` (`.env` is git-ignored):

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

Only this application is dockerized here. The MQTT broker (Mosquitto) and the DIET NLU server (`diet_classifier`, which has its own Dockerfile and compose) run on their own and must be reachable from this machine.

1. Have the Vosk models in `models/vosk/` at the repository root (they are mounted as a volume, not copied into the image).
2. Create `examples/mqtt/.env` from `examples/mqtt/.env.example`:
   - `HA_URL`: inside a container `.local` names (mDNS) do not resolve, so use the **IP** (e.g. `http://192.168.0.82:8123`).
   - `MQTT_BROKER` / `MQTT_PORT` and `NLU_URL`: where the broker and the DIET server are. The defaults (`localhost`) work when they run on the same machine, because the container uses the host network.
3. Start it:

```bash
cd examples/mqtt
docker compose up -d --build
docker compose logs -f assistant
```

- `config/` is mounted, so the regenerated grammars and your edits to `names.json` are kept.
- The language is read from Home Assistant at startup and can be changed **without restarting** through the language topic (see [Language](#language)).
- `network_mode: host` needs Linux (the Raspberry Pi). On Docker Desktop remove that line from `compose.yaml` and set `MQTT_BROKER` and `NLU_URL` to `host.docker.internal` (or the IP).

## Configuration

The grammar files, `names.json`, `valid_entities/` and `valid_intents.json` are described in the [main README](../../README.md#configuration). This application also writes the grammar of the active language to `config/grammars/<lang>.json` at startup and on every language switch.

### Language

The active language is read at startup from the Home Assistant helper `input_select.language` (options `español`, `english`, `deutsch`, `français`, `italiano`; `input_text.language` is still read if there is no selector; the values `es`, `español`, `english`... are all accepted). If the helper is missing or empty, the default (`es`) is used. To support a new language `xx` you need:
- A Vosk model folder in `models/vosk/` whose name contains `-xx-` (e.g. `vosk-model-small-en-us-0.15` for `en`)
- `config/grammar_templates/xx.json`
- The NLU model for `xx` (see `diet_classifier`) and the names of the entities in `config/names.json`

If the Vosk model or the grammar templates are missing, the language is ignored and the previous one is kept. The NLU server (`diet_classifier`) must have a trained model for the language; the language is sent in every request.

#### Changing the language without restarting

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
previous language stays. The topic is configurable with `MQTT_LANGUAGE_TOPIC`... see `.env.example`.

### Application Configuration

`MqttAppConfig` in `run.py` extends the library's `Config` (`src/homelai_rpi/config/config.py`) with the MQTT settings:

```python
@dataclass
class Config:
    LANGUAGE: str = "es"              # overridden by Home Assistant input_select.language
    VOSK_MODELS_DIR: str = "models/vosk"            # VOSK_MODEL_PATH resolves to the model of LANGUAGE
    GRAMMARS_DIR: str = "config/grammars"           # GRAMMARS_PATH -> <LANGUAGE>.json
    GRAMMAR_TEMPLATES_DIR: str = "config/grammar_templates"
    GRAMMARS_DEFAULT_DIR: str = "config/grammars_default"   # GRAMMARS_DEFAULT_PATH -> <LANGUAGE>.json (optional)
    NLU_URL: str = None               # env NLU_URL, default "http://localhost:8000/predict"
    MIN_CONFIDENCE: float = 0.6
    SAMPLE_RATE: int = 16000

@dataclass
class MqttAppConfig(Config):          # run.py
    MQTT_BROKER: str = None           # env MQTT_BROKER, default "localhost"
    MQTT_PORT: int = None             # env MQTT_PORT, default 1883
    MQTT_AUDIO_EXTRA_TOPICS: str = None   # env, default "esp32/comando/#"
    MQTT_LANGUAGE_TOPIC: str = None   # env, default "homelai/config/language"
    MQTT_FEEDBACK_TOPIC: str = None   # env, default "esp32/config/{room}/audio"
    FEEDBACK_ROOMS: str = None        # env, default "salon"
    FEEDBACK_ENABLED: bool = None     # env, default true
```

### Environment variables

`HomeAssistantConfig` and `MqttAppConfig` read these from the environment (set them in `examples/mqtt/.env`):

| Variable      | Default                         | Description                                   |
|---------------|---------------------------------|-----------------------------------------------|
| `HA_URL`      | `http://homelai-pi.local:8123`  | Home Assistant base URL                       |
| `HA_TOKEN`    | *(required)*                    | Long-lived access token                       |
| `HA_TOKEN_FILE` | *(none)*                      | File with the token, used when `HA_TOKEN` is empty |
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

### Start the Application

In a new terminal, from the repository root:

```bash
uv run --extra mqtt examples/mqtt/run.py
```

On startup the application will:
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

`examples/mqtt/feedback.py` has no MQTT or Vosk dependencies; its tests run with `python tests/test_feedback.py`.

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

## Logging

Log format of this application:
```
2025-11-26 10:30:45 - __main__ - INFO - Command: enciende la luz del salon
2025-11-26 10:30:45 - __main__ - INFO - STT completed in 123.32 ms
2025-11-26 10:30:45 - __main__ - INFO - Intent: encender_luz, Confidence: 0.89
2025-11-26 10:30:45 - __main__ - INFO - NLU processing completed in 15.20 ms
```

## Troubleshooting

### DIET Classifier Connection Error

Verify DIET server is running on port 8000:

```bash
curl -s http://localhost:8000/predict -d '{"text": "enciende la luz"}' -H 'Content-Type: application/json'
```

### Home Assistant Connection Error

Check that `HA_URL` and `HA_TOKEN` are correctly set in `examples/mqtt/.env`:

```bash
curl -s -H "Authorization: Bearer $HA_TOKEN" $HA_URL/api/
```

Verify the token is a valid long-lived access token and that the HA instance is reachable from the Raspberry Pi.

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

The service and the device that publishes the audio must use the **same broker**: check `MQTT_BROKER` in `examples/mqtt/.env`. The service only publishes on `homelai/error` when something fails; a command that works is only logged and sent to Home Assistant.
