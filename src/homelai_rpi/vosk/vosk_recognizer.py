from vosk import Model, KaldiRecognizer
import json
from typing import List, Optional
import numpy as np
from ..config import Config, logger


def make_recognizer(model: Model, sample_rate: int, phrases: Optional[List[str]] = None) -> KaldiRecognizer:
    """A recognizer limited to ``phrases``, or one for any sentence when there are none."""
    if phrases:
        # keep accents/ñ: Vosk does not decode \u escapes
        return KaldiRecognizer(model, sample_rate, json.dumps(phrases, ensure_ascii=False))
    return KaldiRecognizer(model, sample_rate)


class Transcription:
    """One utterance, fed to Vosk as the audio arrives.

    Vosk ends a segment by itself after a pause; the text of every segment is kept, so a
    command said with a pause in the middle is not cut.
    """

    def __init__(self, recognizer: KaldiRecognizer):
        self.recognizer = recognizer
        self._segments: List[str] = []

    def accept(self, pcm: bytes) -> None:
        """Feed 16-bit mono PCM at the recognizer's sample rate."""
        if self.recognizer.AcceptWaveform(pcm):
            self._add(self.recognizer.Result())

    def finish(self) -> str:
        """Text of the whole utterance. The recognizer is ready for the next one."""
        self._add(self.recognizer.FinalResult())
        text = " ".join(self._segments)
        self._segments = []
        return text

    def _add(self, result: str) -> None:
        text = json.loads(result).get("text", "").strip()
        if text:
            self._segments.append(text)


class VoskRecognizer:
    """Handles speech-to-text using Vosk."""

    def __init__(self, config: Config):
        self.config = config
        self.model = self._load_model()
        self.grammar = self._load_grammar()
        self.recognizer = make_recognizer(self.model, self.config.SAMPLE_RATE, self.grammar)

    def _load_model(self) -> Model:
        """Load Vosk model."""
        try:
            return Model(self.config.VOSK_MODEL_PATH)
        except Exception as e:
            logger.error(f"Failed to load Vosk model: {e}")
            raise

    def _load_grammar(self) -> list:
        """Load the grammar (list of phrases) of the current language."""
        try:
            with open(self.config.GRAMMARS_PATH, "r", encoding="utf8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Failed to load grammar: {e}")
            raise

    def recognize(self, pcm_bytes: bytes) -> str:
        """Convert a whole utterance of audio bytes to text."""
        pcm_int16 = np.frombuffer(pcm_bytes, dtype=np.int16)
        transcription = Transcription(self.recognizer)
        transcription.accept(pcm_int16.tobytes())
        return transcription.finish()
