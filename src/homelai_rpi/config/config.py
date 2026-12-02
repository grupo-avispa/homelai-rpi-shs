from dataclasses import dataclass
import logging
from pathlib import Path
import os
from typing import Optional

from ..text import clean_text

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

DEFAULT_LANGUAGE = "es"

# Values accepted in Home Assistant's input_select.language -> language code
# (the code is the folder/file suffix used for models, grammars and templates)
LANGUAGE_ALIASES = {
    "es": "es", "espanol": "es", "spanish": "es",
    "en": "en", "english": "en", "ingles": "en",
    "fr": "fr", "french": "fr", "frances": "fr", "francais": "fr",
    "it": "it", "italian": "it", "italiano": "it",
    "de": "de", "german": "de", "aleman": "de", "deutsch": "de",
    "pt": "pt", "portuguese": "pt", "portugues": "pt",
    "nl": "nl", "dutch": "nl",
    "pl": "pl", "polish": "pl",
    "ca": "ca", "catalan": "ca",
}


def normalize_language(value: str) -> Optional[str]:
    """Map a free-form language name (e.g. 'Español', 'english') to a language code."""
    cleaned = clean_text((value or "").strip().lower())
    if not cleaned:
        return None
    return LANGUAGE_ALIASES.get(cleaned, cleaned if len(cleaned) <= 3 else None)


@dataclass
class Config:
    _package_path: Path = Path(__file__).parent.parent.parent.parent
    """Configuration constants."""
    LANGUAGE: str = DEFAULT_LANGUAGE
    VOSK_MODELS_DIR: str = os.path.join(_package_path, "models/vosk")
    GRAMMARS_DIR: str = os.path.join(_package_path, "config/grammars")
    GRAMMAR_TEMPLATES_DIR: str = os.path.join(_package_path, "config/grammar_templates")
    GRAMMARS_DEFAULT_DIR: str = os.path.join(_package_path, "config/grammars_default")
    NAMES_PATH: str = os.path.join(_package_path, "config/names.json")
    VALID_ENTITIES_DIR: str = os.path.join(_package_path, "config/valid_entities")
    VALID_INTENTS_PATH: str = os.path.join(_package_path, "config/valid_intents.json")
    NLU_URL: str = None      # env NLU_URL, default "http://localhost:8000/predict"

    MQTT_BROKER: str = None  # env MQTT_BROKER, default "localhost"
    MQTT_PORT: int = None    # env MQTT_PORT, default 1883
    MQTT_KEEPALIVE: int = 60
    MQTT_AUDIO_TOPIC: str = "esp32/audio/#"
    MQTT_AUDIO_EXTRA_TOPICS: str = None  # env MQTT_AUDIO_EXTRA_TOPICS (comma separated), default "esp32/comando/#"
    MQTT_LANGUAGE_TOPIC: str = None      # env MQTT_LANGUAGE_TOPIC, default "homelai/config/language"
    MQTT_FEEDBACK_TOPIC: str = None      # env MQTT_FEEDBACK_TOPIC, default "esp32/config/{room}/audio"
    FEEDBACK_ROOMS: str = None           # env FEEDBACK_ROOMS (comma separated), default "salon"
    FEEDBACK_ENABLED: bool = None        # env FEEDBACK_ENABLED, default true
    MQTT_ERROR_TOPIC: str = "homelai/error"
    MQTT_BASE_TOPIC: str = "homelai/intent/"
    MIN_CONFIDENCE: float = 0.6
    SAMPLE_RATE: int = 16000

    def __post_init__(self) -> None:
        """Resolve NLU and MQTT settings from the environment at instantiation time (after load_dotenv)."""
        if self.NLU_URL is None:
            self.NLU_URL = os.getenv("NLU_URL", "http://localhost:8000/predict")
        if self.MQTT_BROKER is None:
            self.MQTT_BROKER = os.getenv("MQTT_BROKER", "localhost")
        if self.MQTT_PORT is None:
            self.MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
        if self.MQTT_AUDIO_EXTRA_TOPICS is None:
            self.MQTT_AUDIO_EXTRA_TOPICS = os.getenv("MQTT_AUDIO_EXTRA_TOPICS", "esp32/comando/#")
        if self.MQTT_LANGUAGE_TOPIC is None:
            self.MQTT_LANGUAGE_TOPIC = os.getenv("MQTT_LANGUAGE_TOPIC", "homelai/config/language")
        if self.MQTT_FEEDBACK_TOPIC is None:
            self.MQTT_FEEDBACK_TOPIC = os.getenv("MQTT_FEEDBACK_TOPIC", "esp32/config/{room}/audio")
        if self.FEEDBACK_ROOMS is None:
            self.FEEDBACK_ROOMS = os.getenv("FEEDBACK_ROOMS", "salon")
        if self.FEEDBACK_ENABLED is None:
            self.FEEDBACK_ENABLED = os.getenv("FEEDBACK_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")

    @property
    def AUDIO_TOPICS(self) -> list:
        """Every topic the audio of the ears arrives on: the main one plus the extra ones."""
        extra = [t.strip() for t in (self.MQTT_AUDIO_EXTRA_TOPICS or "").split(",") if t.strip()]
        return [self.MQTT_AUDIO_TOPIC] + [t for t in extra if t != self.MQTT_AUDIO_TOPIC]

    @staticmethod
    def _find_vosk_model(models_dir: str, language: str) -> Optional[str]:
        """Find the Vosk model folder for a language (e.g. vosk-model-small-es-0.42 for 'es')."""
        candidates = sorted(Path(models_dir).glob(f"vosk-model*-{language}-*"))
        candidates = [c for c in candidates if c.is_dir()]
        return str(candidates[-1]) if candidates else None

    @property
    def VOSK_MODEL_PATH(self) -> str:
        """Path of the Vosk model for the current language."""
        model = self._find_vosk_model(self.VOSK_MODELS_DIR, self.LANGUAGE)
        if model is None:
            raise FileNotFoundError(
                f"No Vosk model for language '{self.LANGUAGE}' in {self.VOSK_MODELS_DIR}"
            )
        return model

    @property
    def GRAMMARS_PATH(self) -> str:
        """Path of the grammars file for the current language."""
        return os.path.join(self.GRAMMARS_DIR, f"{self.LANGUAGE}.json")

    @property
    def GRAMMARS_DEFAULT_PATH(self) -> str:
        """Path of the fixed default phrases file for the current language (optional)."""
        return os.path.join(self.GRAMMARS_DEFAULT_DIR, f"{self.LANGUAGE}.json")

    @property
    def VALID_ENTITIES_PATH(self) -> str:
        """Path of the valid entities file for the current language."""
        return os.path.join(self.VALID_ENTITIES_DIR, f"{self.LANGUAGE}.json")

    @property
    def GRAMMAR_TEMPLATES_PATH(self) -> str:
        """Path of the grammar templates file for the current language."""
        return os.path.join(self.GRAMMAR_TEMPLATES_DIR, f"{self.LANGUAGE}.json")

    def set_language(self, value: str) -> bool:
        """Switch to the language named by ``value`` if it has a Vosk model and grammar templates.

        Returns True if the language is now active, False if it was kept unchanged.
        """
        language = normalize_language(value)
        if language is None:
            logger.warning(f"Unrecognized language '{value}', keeping '{self.LANGUAGE}'")
            return False
        if self._find_vosk_model(self.VOSK_MODELS_DIR, language) is None:
            logger.warning(f"No Vosk model for language '{language}', keeping '{self.LANGUAGE}'")
            return False
        if not os.path.isfile(os.path.join(self.GRAMMAR_TEMPLATES_DIR, f"{language}.json")):
            logger.warning(f"No grammar templates for language '{language}', keeping '{self.LANGUAGE}'")
            return False
        self.LANGUAGE = language
        return True

@dataclass
class HomeAssistantConfig:
    """Configuration for Home Assistant API.

    Environment variables (HA_URL, HA_TOKEN, HA_TIMEOUT) are read at
    instantiation time so that ``dotenv.load_dotenv()`` can be called
    before creating an instance.
    """

    url: str = None
    token: str = None
    timeout: int = None

    def __post_init__(self) -> None:
        """Resolve environment variables at instantiation time."""
        if self.url is None:
            self.url = os.getenv(
                "HA_URL", "http://homelai-pi.local:8123"
            )
        if self.token is None:
            self.token = os.getenv(
                "HA_TOKEN", "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiI3NDk5ZTE5ZDE1ZDM0ZjVkOTE5NWE5NGVlNjk2NmE1MiIsImlhdCI6MTc4MDU2NDcyOCwiZXhwIjoyMDk1OTI0NzI4fQ.cOwAognShHq1XwhRnflf2mcYT7wyEFyIrZA5AcGaY5M"
            )
        if self.timeout is None:
            self.timeout = int(os.getenv("HA_TIMEOUT", "10"))