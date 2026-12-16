"""Wyoming event handler: one connection, one transcription at a time.

The client (Home Assistant's ``wyoming`` integration) sends ``transcribe`` with the language,
then ``audio-start``, ``audio-chunk``... and ``audio-stop``; the server answers ``transcript``.
Vosk decodes each chunk as it arrives, so only the end of the utterance is left at ``audio-stop``.
"""

import asyncio
import logging
import time
from typing import Callable, Optional

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioChunkConverter, AudioStart, AudioStop
from wyoming.event import Event
from wyoming.info import Describe, Info
from wyoming.server import AsyncEventHandler

from ..vosk.vosk_recognizer import Transcription, make_recognizer
from .languages import Languages

_LOGGER = logging.getLogger(__name__)

SAMPLE_RATE = 16000


class VoskEventHandler(AsyncEventHandler):
    """Answer ``describe`` and transcribe audio with Vosk."""

    def __init__(
        self,
        info: Info,
        languages: Languages,
        default_language: str,
        *args,
        new_recognizer: Callable = make_recognizer,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.info_event = info.event()
        self.languages = languages
        self.default_language = default_language
        self.new_recognizer = new_recognizer
        self.language = default_language
        self.transcription: Optional[Transcription] = None
        self.converter = AudioChunkConverter(rate=SAMPLE_RATE, width=2, channels=1)
        self.started = 0.0

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            await self.write_event(self.info_event)
            return True

        if Transcribe.is_type(event.type):
            requested = Transcribe.from_event(event).language
            self.language = self.languages.resolve(requested) or self.default_language
            if requested and self.languages.resolve(requested) is None:
                _LOGGER.warning("No Vosk model for language %r: using %s", requested, self.language)
            return True

        if AudioStart.is_type(event.type):
            await self._start()
            return True

        if AudioChunk.is_type(event.type):
            if self.transcription is None:
                await self._start()
            chunk = self.converter.convert(AudioChunk.from_event(event))
            await asyncio.to_thread(self.transcription.accept, chunk.audio)
            return True

        if AudioStop.is_type(event.type):
            text = ""
            if self.transcription is not None:
                text = await asyncio.to_thread(self.transcription.finish)
            await self.write_event(Transcript(text=text, language=self.language).event())
            _LOGGER.info(
                "Transcript (%s, %.0f ms after audio-start): %r",
                self.language, (time.perf_counter() - self.started) * 1000, text,
            )
            self.transcription = None
            self.language = self.default_language
            return False

        return True

    async def _start(self) -> None:
        """A new utterance in the current language, with the grammar as it is now."""
        self.started = time.perf_counter()
        language = self.language
        model = await self.languages.model(language)
        phrases = self.languages.phrases(language)
        recognizer = await asyncio.to_thread(self.new_recognizer, model, SAMPLE_RATE, phrases)
        self.transcription = Transcription(recognizer)
        self.converter = AudioChunkConverter(rate=SAMPLE_RATE, width=2, channels=1)
