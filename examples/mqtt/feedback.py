"""Feedback to the ear (the ESP32): short spoken phrases and the language they are said in.

After processing a command the assistant tells the ear what to say. The ear stores recorded phrases in its flash
(one set per language) and the assistant only sends the *event* name:

    esp32/config/<room>/audio   {"reproducir": "hecho", "idioma": "es"}

``idioma`` is the language of the assistant (the one of Vosk and DIET, i.e. Home Assistant's
``input_select.language``). The ear stores it, so the phrases it says by itself ("Dime", "Listo"...) are in the same
language. A message may carry only ``{"idioma": "es"}`` to change the language without saying anything.

This module has no dependency on MQTT or Vosk: ``publish`` is any function ``publish(topic, payload)``.
"""

import json
import re
from typing import Callable, Iterable, List, Optional, Set

# Events the ear knows (it has a recorded phrase for each, in every language it carries).
DONE = "hecho"                    # the command was executed
NOT_UNDERSTOOD = "no_entendido"   # nothing recognized, no intent, or no target
COULD_NOT = "no_he_podido"        # understood, but not possible: Home Assistant failed, or the zone/device does not exist
ERROR = "error"                   # unexpected failure while processing

EVENTS = (DONE, NOT_UNDERSTOOD, COULD_NOT, ERROR)

_ROOM_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_LANG_RE = re.compile(r"^[a-z]{2,3}$")


def valid_room(room: str) -> bool:
    """A room is the last segment of the audio topic; it ends up in a topic, so only safe characters."""
    return bool(room) and _ROOM_RE.match(room) is not None


def parse_rooms(value: Optional[str]) -> List[str]:
    """'salon, cocina' -> ['salon', 'cocina'] (invalid names are dropped)."""
    return [r for r in (p.strip() for p in (value or "").split(",")) if valid_room(r)]


class EarFeedback:
    """Publishes spoken feedback and the language to the ears (one per room)."""

    def __init__(
        self,
        publish: Callable[[str, str], None],
        topic_template: str,
        language: Callable[[], str],
        rooms: Iterable[str] = (),
        enabled: bool = True,
    ):
        self._publish = publish
        self.topic_template = topic_template
        self._language = language
        self.enabled = enabled
        self._rooms: Set[str] = {r for r in rooms if valid_room(r)}

    def topic(self, room: str) -> str:
        return self.topic_template.format(room=room)

    def remember(self, room: str) -> None:
        """A room that sent audio is a room with an ear: it gets the language announcements too."""
        if valid_room(room):
            self._rooms.add(room)

    @property
    def rooms(self) -> List[str]:
        return sorted(self._rooms)

    def event(self, room: str, name: str) -> bool:
        """Say ``name`` in ``room``. Returns False if nothing was sent."""
        if not self.enabled or not valid_room(room) or not _is_event_name(name):
            return False
        self.remember(room)
        self._publish(self.topic(room), self._payload(name))
        return True

    def announce_language(self, rooms: Optional[Iterable[str]] = None) -> int:
        """Tell the ears the current language (no phrase). Returns how many rooms were told."""
        if not self.enabled:
            return 0
        lang = self._language()
        if not _LANG_RE.match(lang or ""):
            return 0
        targets = [r for r in (rooms if rooms is not None else self.rooms) if valid_room(r)]
        for room in targets:
            self._publish(self.topic(room), json.dumps({"idioma": lang}))
        return len(targets)

    def _payload(self, name: str) -> str:
        data = {"reproducir": name}
        lang = self._language()
        if _LANG_RE.match(lang or ""):
            data["idioma"] = lang
        return json.dumps(data)


def _is_event_name(name: str) -> bool:
    return bool(re.match(r"^[a-z0-9_]{1,28}$", name or ""))
