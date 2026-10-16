"""Vosk grammar generation from the phrase templates of a language."""

from typing import Dict, List


def build_grammar(templates: Dict[str, List[str]], names: Dict[str, List[str]], wake_word: str) -> List[str]:
    """Expand the phrase templates of a language into the list of phrases Vosk may recognize.

    Args:
        templates: ``config/grammar_templates/<lang>.json`` ({"light": [...], "plug": [...],
            "cover": [...], "stop": [...]}) with ``{keyword}`` and ``{name}`` placeholders.
        names: names of the lights, plugs and covers ({"light": [...], "plug": [...], "cover": [...]}).
        wake_word: replaces ``{keyword}``.
    """
    grammars = []
    for key in ("light", "plug", "cover"):
        for name in names.get(key, []):
            grammars.extend(t.replace("{name}", name) for t in templates.get(key, []))

    # Generic stop commands for covers
    grammars.extend(templates.get("stop", []))

    return [g.replace("{keyword}", wake_word) for g in grammars]
