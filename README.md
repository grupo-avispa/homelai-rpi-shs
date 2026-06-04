# HomeLAI-RPI

Voice-controlled home automation system using Speech-to-Text (STT) and Natural Language Processing (NLP) on Raspberry Pi.

## Overview

HomeLAI-RPI is a voice recognition service that processes audio from ESP32 devices, converts speech to text using Vosk, extracts intents using DIET classifier, and controls devices directly via the Home Assistant REST API.

## Architecture

```
ESP32 Device → MQTT Audio → Raspberry Pi → Vosk STT → DIET NLU → Home Assistant REST API
```

### Component Flow

1. **Audio Capture**: ESP32 devices capture voice commands and publish PCM audio data via MQTT
2. **Speech Recognition**: Vosk converts audio to text (Spanish language model) using dynamically generated grammars
3. **Intent Recognition**: DIET classifier processes text to extract intents and entities
4. **Device Control**: Validated commands are sent directly to the Home Assistant REST API

## Features

- Wake word detection (configurable, default: "oreja")
- Real-time speech-to-text conversion
- Intent and entity extraction
- Multi-room support
- Dynamic grammar generation from Home Assistant device names
- Direct Home Assistant API integration (lights, plugs, covers)
- Configurable confidence threshold
- Error handling and logging
- MQTT-based audio ingestion

## Requirements

### Hardware

- Raspberry Pi (tested on Raspberry Pi 4 - 8GB RAM)
- ESP32-S3-Korvo-2 V3
- Network connectivity (WiFi/Ethernet)

### Software

- Python 3.10
- MQTT Broker (Mosquitto)
- DIET Classifier NLU Server (HTTP, port 8000)
- Home Assistant instance
- uv (Python package manager)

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

### 4. Download Vosk Model

Download the Spanish Vosk model and place it in the models directory:

```bash
cd models/vosk
wget https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip
unzip vosk-model-small-es-0.42.zip
cd ../..
```

### 5. Set Up DIET Classifier NLU Server

Clone and set up the DIET classifier:

```bash
cd ..
git clone https://github.com/opfernandez/diet_classifier_pytorch.git
cd diet_classifier_pytorch
uv sync
```

Train the model (if needed) or use a pre-trained model:

```bash
cd scripts
uv run ./train.py
```

Start the DIET inference server (listens on `localhost:8000` by default):

```bash
uv run ./inference_server.py
```

### 6. Configure MQTT Broker

Ensure Mosquitto or another MQTT broker is running and accessible at `localhost:1883`.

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

Edit `scripts/.env`:

```env
HA_URL=http://your-home-assistant-host:8123
HA_TOKEN=your_long_lived_access_token
HA_TIMEOUT=10
```

To generate a long-lived access token in Home Assistant, go to your profile → Security → Long-lived access tokens.

## Configuration

### Config Files

#### `config/keyword.json`

Stores the wake word used to activate voice commands:

```json
{
  "keyword": "oreja"
}
```

Use `scripts/change_keyword.py` to change the wake word (see [Changing the Wake Word](#changing-the-wake-word)).

#### `config/grammars.json`

Generated automatically at startup from Home Assistant device friendly names. Do not edit manually — it is overwritten each time the service starts.

#### `config/valid_entities.json`

Lists valid entities organized by categories:

```json
{
  "sala": ["salon", "cocina", "dormitorio", "garaje"],
  "dispositivo": ["luz", "persiana", "temperatura", "puerta"]
}
```

#### `config/valid_intents.json`

Lists valid intents organized by categories.

### Application Configuration

Edit `src/homelai_rpi/config/config.py` to modify system parameters:

```python
@dataclass
class Config:
    VOSK_MODEL_PATH: str = "models/vosk/vosk-model-small-es-0.42"
    GRAMMARS_PATH: str = "config/grammars.json"
    KEYWORD_PATH: str = "config/keyword.json"
    NLU_URL: str = "http://localhost:8000/predict"
    MQTT_BROKER: str = "localhost"
    MQTT_PORT: int = 1883
    WAKE_WORD: str = load_keyword()   # loaded from keyword.json
    MIN_CONFIDENCE: float = 0.6
    SAMPLE_RATE: int = 16000
```

### Home Assistant Configuration

`HomeAssistantConfig` reads credentials from environment variables (set via `scripts/.env`):

| Variable     | Default                         | Description                     |
|--------------|---------------------------------|---------------------------------|
| `HA_URL`     | `http://homelai-pi.local:8123`  | Home Assistant base URL         |
| `HA_TOKEN`   | *(required)*                    | Long-lived access token         |
| `HA_TIMEOUT` | `10`                            | Request timeout in seconds      |

## Usage

### Start the DIET Classifier Server

```bash
cd ../diet_classifier_pytorch/scripts
uv run ./inference_server.py
```

### Start the HomeLAI Service

In a new terminal, from the repository root:

```bash
cd scripts
uv run ./run.py
```

On startup the service will:
1. Fetch all lights (`switch.light_*`), plugs (`switch.plug_*`), and covers (`cover.*`) from Home Assistant
2. Generate `config/grammars.json` from their friendly names
3. Connect to the MQTT broker and start listening for audio

### Changing the Wake Word

Use the interactive script to change the wake word:

```bash
uv run scripts/change_keyword.py
```

Or pass the new keyword directly as an argument:

```bash
uv run scripts/change_keyword.py hola
```

Restart the service after changing the wake word for it to take effect.

### MQTT Topics

#### Subscribed Topics

- `esp32/audio/<room>`: Receives PCM audio data from ESP32 devices

#### Published Topics

- `homelai/error`: Publishes error messages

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
<wake_word> <command>
```

Examples:
- "oreja enciende la luz del salon"
- "oreja apaga la luz del dormitorio"
- "oreja sube la persiana del salon"
- "oreja activa el enchufe del garaje"
- "oreja para la persiana"

## DIET Classifier NLU

### About DIET Classifier

This project uses [DIET Classifier PyTorch](https://github.com/opfernandez/diet_classifier_pytorch.git), a lightweight PyTorch implementation of the DIET (Dual Intent and Entity Transformer) architecture for intent classification and entity recognition. Communication uses HTTP (`POST /predict`).

### Training Data

Training data is located in `diet_classifier_pytorch/data/data.yml`. Add new intents and examples:

```yaml
nlu:
- intent: encender_luz
  examples: |
    - enciende la luz
    - prende la luz de [salon](sala)
    - activa la luz del [dormitorio](sala)
```

### Training the Model

```bash
cd diet_classifier_pytorch/scripts
uv run ./train.py
```

The trained model will be saved to `diet_classifier_pytorch/models/diet_model.pt`.

### Validation

```bash
cd diet_classifier_pytorch/scripts
uv run ./validation.py
```

## Code Structure

### Main Application (`scripts/run.py`)

- **VoiceAssistant**: Main coordinator that orchestrates the pipeline
- **`_update_grammars()`**: Fetches HA device names and regenerates `grammars.json` at startup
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
- **`load_keyword()`**: Reads wake word from `config/keyword.json`
- **logger**: Centralized logging configuration

## Project Structure

```
homelai-rpi/
├── config/
│   ├── grammars.json        # Auto-generated from HA device names
│   ├── keyword.json         # Wake word configuration
│   ├── valid_entities.json
│   └── valid_intents.json
├── models/
│   └── vosk/               # Vosk speech models
├── scripts/
│   ├── .env.example         # Template for HA credentials
│   ├── change_keyword.py    # Wake word management utility
│   └── run.py              # Main application entry point
└── src/
    └── homelai_rpi/
        ├── config/          # Configuration module
        ├── diet/            # DIET HTTP client
        ├── ha_api/          # Home Assistant REST API client
        └── vosk/            # Vosk recognizer module
```

## Performance

Typical processing times on Raspberry Pi 4:

- STT (Vosk): 100-400ms
- NLU (DIET): 10-50ms
- HA API call: 50-200ms
- Total: 160-650ms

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

Ensure the model path in `Config.VOSK_MODEL_PATH` matches the downloaded model location.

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

If `grammars.json` is not being updated with your HA devices, check:
- HA connection and token are valid
- Devices follow the expected entity ID prefixes: `switch.light_*`, `switch.plug_*`, `cover.*`

### Low Confidence Scores

- Add more training examples to `diet_classifier_pytorch/data/data.yml`
- Retrain the model: `cd diet_classifier_pytorch/scripts && uv run ./train.py`
- Adjust `MIN_CONFIDENCE` threshold in configuration
- Improve audio quality from ESP32 devices

### MQTT Connection Issues

```bash
systemctl status mosquitto
mosquitto_sub -h localhost -t "esp32/audio/#"
```

## Adding New Devices

1. Add the device to Home Assistant — it will be picked up automatically on next service start if it follows the `switch.light_*`, `switch.plug_*`, or `cover.*` naming convention
2. Update training data in `diet_classifier_pytorch/data/data.yml` if a new intent type is needed
3. Update `config/valid_entities.json` if new entity categories are needed

## Related Projects

- [DIET Classifier PyTorch](https://github.com/opfernandez/diet_classifier_pytorch.git) - NLU model for intent and entity recognition

## License

This project is licensed under the MIT License - see the LICENSE file for details.
