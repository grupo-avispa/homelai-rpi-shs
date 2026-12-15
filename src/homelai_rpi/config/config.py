from dataclasses import dataclass
import logging
from pathlib import Path
import os
from typing import Dict, Optional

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


def _model_language(folder_name: str) -> Optional[str]:
    """Language code in a Vosk model folder name: the first 2-3 letter part after the size.

    vosk-model-small-es-0.42 -> es, vosk-model-small-en-us-0.15 -> en, vosk-model-fr-0.22 -> fr
    """
    for part in folder_name.split("-")[2:]:
        if part == "small":
            continue
        return part if 2 <= len(part) <= 3 and part.isalpha() else None
    return None


def find_vosk_model(models_dir: str, language: str) -> Optional[str]:
    """Find the Vosk model folder for a language (e.g. vosk-model-small-es-0.42 for 'es').

    With several models of the language, the last one by name.
    """
    candidates = sorted(Path(models_dir).glob(f"vosk-model*-{language}-*"))
    candidates = [c for c in candidates if c.is_dir()]
    return str(candidates[-1]) if candidates else None


def find_vosk_models(models_dir: str) -> Dict[str, str]:
    """{language: model folder} of every Vosk model in ``models_dir``, as find_vosk_model picks them."""
    languages = {_model_language(c.name) for c in Path(models_dir).glob("vosk-model*") if c.is_dir()}
    found = {lang: find_vosk_model(models_dir, lang) for lang in sorted(languages - {None})}
    return {lang: path for lang, path in found.items() if path}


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

    MIN_CONFIDENCE: float = 0.6
    SAMPLE_RATE: int = 16000

    def __post_init__(self) -> None:
        """Resolve the NLU settings from the environment at instantiation time (after load_dotenv)."""
        if self.NLU_URL is None:
            self.NLU_URL = os.getenv("NLU_URL", "http://localhost:8000/predict")

    @staticmethod
    def _find_vosk_model(models_dir: str, language: str) -> Optional[str]:
        """Find the Vosk model folder for a language (e.g. vosk-model-small-es-0.42 for 'es')."""
        return find_vosk_model(models_dir, language)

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

    Environment variables (HA_URL, HA_TOKEN, HA_TOKEN_FILE, HA_TIMEOUT) are read at
    instantiation time so that ``dotenv.load_dotenv()`` can be called
    before creating an instance.

    The token is ``token`` if set, otherwise the content of ``token_file``, read on
    every request: the HomeLAI stack writes that file after Home Assistant starts and
    may replace it.
    """

    url: str = None
    token: str = None
    timeout: int = None
    token_file: str = None

    def __post_init__(self) -> None:
        """Resolve environment variables at instantiation time."""
        if self.url is None:
            self.url = os.getenv(
                "HA_URL", "http://homelai-pi.local:8123"
            )
        if self.token is None:
            self.token = os.getenv("HA_TOKEN", "")
        if self.token_file is None:
            self.token_file = os.getenv("HA_TOKEN_FILE", "")
        if self.timeout is None:
            self.timeout = int(os.getenv("HA_TIMEOUT", "10"))

    def current_token(self) -> str:
        """The token to send: ``token``, or the content of ``token_file`` ("" if there is none yet)."""
        if self.token:
            return self.token
        if self.token_file:
            try:
                return Path(self.token_file).read_text(encoding="utf-8").strip()
            except OSError:
                return ""
        return ""
