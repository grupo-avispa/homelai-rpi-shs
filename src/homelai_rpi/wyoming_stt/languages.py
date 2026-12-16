"""The Vosk models and grammars of the languages the Wyoming server transcribes.

A language is available when ``models_dir`` has a Vosk model for it. Its model is loaded the
first time it is needed (or at start with --preload-language) and stays loaded.

Its grammar is built from the names of the Home Assistant entities (see ``homelai_rpi.grammar``)
and rebuilt when they change. Until the names have been read once (no token yet, Home Assistant
not up), and for a language without grammar templates, Vosk recognizes any sentence.
"""

import asyncio
import logging
from pathlib import Path
from typing import Callable, Dict, List, Optional

from ..config import find_vosk_models, normalize_language
from ..entities import EntityCatalog
from ..grammar import home_assistant_entities, language_phrases, load_json
from ..ha_api import HomeAssistantManager

_LOGGER = logging.getLogger(__name__)

# While the names have never been read, try again this often (the stack writes the token
# file only after Home Assistant has started).
RETRY_SECONDS = 30


def language_code(value: Optional[str]) -> Optional[str]:
    """Language code of a Wyoming language ('es', 'es-ES', 'en_US', 'english'...)."""
    if not value:
        return None
    return normalize_language(value.replace("_", "-").split("-")[0])


class Languages:
    """Vosk models and grammars, per language."""

    def __init__(
        self,
        models_dir: str,
        config_dir: str,
        home_assistant: Optional[HomeAssistantManager] = None,
        use_grammar: bool = True,
        load_model: Optional[Callable[[str], object]] = None,
    ):
        self.models: Dict[str, str] = find_vosk_models(models_dir)
        self.config_dir = Path(config_dir)
        self.home_assistant = home_assistant if use_grammar else None
        self.use_grammar = use_grammar
        self.catalog = EntityCatalog(str(self.config_dir / "names.json"))
        self._load_model = load_model or _vosk_model
        self._loaded: Dict[str, object] = {}
        self._phrases: Dict[str, Optional[List[str]]] = {}
        self._locks: Dict[str, asyncio.Lock] = {}
        self._entities: Optional[dict] = None   # last names read from Home Assistant
        self._status: Optional[str] = None       # last refresh problem logged, to log each one once

    @property
    def codes(self) -> List[str]:
        """Codes of the available languages."""
        return sorted(self.models)

    def resolve(self, value: Optional[str]) -> Optional[str]:
        """The available language ``value`` names, or None."""
        code = language_code(value)
        return code if code in self.models else None

    def phrases(self, language: str) -> Optional[List[str]]:
        """Current grammar of a loaded language; None means any sentence."""
        return self._phrases.get(language)

    async def model(self, language: str):
        """The Vosk model of an available language, loading it the first time."""
        lock = self._locks.setdefault(language, asyncio.Lock())
        async with lock:
            if language not in self._loaded:
                path = self.models[language]
                _LOGGER.info("Loading the Vosk model of %s: %s", language, path)
                self._loaded[language] = await asyncio.to_thread(self._load_model, path)
                self._phrases[language] = self._build_phrases(language)
        return self._loaded[language]

    async def refresh(self) -> None:
        """Read the names from Home Assistant; rebuild the grammars of the loaded languages if they changed."""
        if self.home_assistant is None:
            return
        if not self.home_assistant.config.current_token():
            self._log_status(
                "no-token",
                "No Home Assistant token yet (%s): any sentence until there is one",
                self.home_assistant.config.token_file or "no token or token file",
            )
            return
        try:
            states = await asyncio.to_thread(self.home_assistant.get_states)
        except Exception as e:
            self._log_status(
                f"error:{type(e).__name__}",
                "Could not read the names from Home Assistant at %s: %s",
                self.home_assistant.base_url, e,
            )
            return
        self._log_status("ok", "Reading names from Home Assistant at %s", self.home_assistant.base_url)
        entities = home_assistant_entities(states)
        if entities == self._entities:
            return
        self._entities = entities
        for language in list(self._loaded):
            self._phrases[language] = self._build_phrases(language)

    async def refresh_forever(self, seconds: float) -> None:
        """refresh() every ``seconds``; more often while the names have never been read."""
        while True:
            try:
                await self.refresh()
            except Exception:
                _LOGGER.exception("Unexpected error reading the names from Home Assistant")
            await asyncio.sleep(seconds if self._entities is not None else min(seconds, RETRY_SECONDS))

    def _build_phrases(self, language: str) -> Optional[List[str]]:
        if not self.use_grammar or self._entities is None:
            return None
        templates_path = self.config_dir / "grammar_templates" / f"{language}.json"
        if not templates_path.is_file():
            _LOGGER.warning("No grammar templates for %s (%s): any sentence", language, templates_path)
            return None
        try:
            templates = load_json(str(templates_path))
            defaults = load_json(str(self.config_dir / "grammars_default" / f"{language}.json"), default=[])
            phrases = language_phrases(language, self._entities, self.catalog, templates, defaults)
        except Exception as e:
            _LOGGER.error("Could not build the grammar of %s: %s; keeping the previous one", language, e)
            return self._phrases.get(language)
        _LOGGER.info("Grammar of %s: %d phrases", language, len(phrases))
        _LOGGER.debug("Phrases of %s: %s", language, phrases)
        return phrases or None

    def _log_status(self, status: str, message: str, *args) -> None:
        """Log a refresh result when it differs from the previous one (warnings for problems)."""
        if status == self._status:
            return
        self._status = status
        _LOGGER.log(logging.INFO if status == "ok" else logging.WARNING, message, *args)


def _vosk_model(path: str):
    from vosk import Model

    return Model(path)
