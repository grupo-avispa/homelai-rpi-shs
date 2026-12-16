"""Vosk grammar: the phrases Vosk may recognize.

The phrases come from the templates of a language (``config/grammar_templates/<lang>.json``)
filled with the names of the Home Assistant entities, plus the optional fixed phrases of
``config/grammars_default/<lang>.json``. The Wyoming server and the MQTT example build them the
same way.
"""

import json
import os
from typing import Dict, Iterable, List, Optional, Set

from .entities import EntityCatalog

# Home Assistant entities the grammar knows, by key: (entity_id prefix, kind in names.json).
# The id of an entity is what follows the prefix (switch.light_<id>, cover.<id>...).
ENTITY_PREFIXES = {
    "light": ("switch.light_", "sala"),
    "plug": ("switch.plug_", "dispositivo"),
    "cover": ("cover.", "sala"),
    "mode": ("automation.mode_", "modo"),
}

# Keys whose names fill the templates (modes are valid entities for DIET but have no phrases)
_TEMPLATE_KEYS = ("light", "plug", "cover")


def build_grammar(templates: Dict[str, List[str]], names: Dict[str, List[str]]) -> List[str]:
    """Expand the phrase templates of a language into the list of phrases Vosk may recognize.

    Args:
        templates: ``config/grammar_templates/<lang>.json`` ({"light": [...], "plug": [...],
            "cover": [...], "stop": [...]}) with the ``{name}`` placeholder.
        names: names of the lights, plugs and covers ({"light": [...], "plug": [...], "cover": [...]}).
    """
    grammars = []
    for key in _TEMPLATE_KEYS:
        for name in names.get(key, []):
            grammars.extend(t.replace("{name}", name) for t in templates.get(key, []))

    # Generic stop commands for covers
    grammars.extend(templates.get("stop", []))

    return grammars


def entities_by_id(states: List[dict], prefix: str) -> Dict[str, Optional[str]]:
    """{id: friendly_name} of the entities whose entity_id starts with ``prefix``."""
    return {
        s["entity_id"][len(prefix):]: s.get("attributes", {}).get("friendly_name")
        for s in states if s.get("entity_id", "").startswith(prefix)
    }


def home_assistant_entities(states: List[dict]) -> Dict[str, Dict[str, Optional[str]]]:
    """The entities the grammar knows, from Home Assistant's ``/api/states``.

    Returns ``{"light": {id: friendly_name}, "plug": {...}, "cover": {...}, "mode": {...}}``.
    """
    return {key: entities_by_id(states, prefix) for key, (prefix, _) in ENTITY_PREFIXES.items()}


def entity_ids(entities: Dict[str, Dict[str, Optional[str]]]) -> Dict[str, Set[str]]:
    """{kind: ids} of the zones ('sala'), devices ('dispositivo') and modes ('modo') in ``entities``."""
    ids: Dict[str, Set[str]] = {"sala": set(), "dispositivo": set(), "modo": set()}
    for key, (_, kind) in ENTITY_PREFIXES.items():
        ids[kind] |= set(entities.get(key, {}))
    return ids


def load_json(path: str, default=None):
    """Content of a JSON file, or ``default`` if the file does not exist."""
    if default is not None and not os.path.isfile(path):
        return default
    with open(path, "r", encoding="utf8") as f:
        return json.load(f)


def language_phrases(
    language: str,
    entities: Dict[str, Dict[str, Optional[str]]],
    catalog: EntityCatalog,
    templates: Dict[str, List[str]],
    defaults: Iterable[str] = (),
) -> List[str]:
    """Phrases of a language for the entities found in Home Assistant.

    The names come from the entity catalog (names.json) in ``language``; the Home Assistant
    friendly name is only used for entities that are not in the catalog. The fixed ``defaults``
    are added without duplicates.
    """
    names = {
        key: [
            name
            for entity_id, friendly in entities.get(key, {}).items()
            for name in catalog.names(ENTITY_PREFIXES[key][1], entity_id, language, friendly)
        ]
        for key in _TEMPLATE_KEYS
    }
    phrases = build_grammar(templates, names)
    known = set(phrases)
    phrases.extend(d for d in defaults if d not in known)
    return phrases
