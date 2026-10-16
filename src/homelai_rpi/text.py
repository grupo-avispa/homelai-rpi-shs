"""Text helpers."""

import string
import unicodedata


def clean_text(text: str) -> str:
    """Remove accents and punctuation from text."""
    nfkd_form = unicodedata.normalize("NFKD", text)
    text_without_accents = "".join(c for c in nfkd_form if not unicodedata.combining(c))
    return text_without_accents.translate(str.maketrans("", "", string.punctuation)).strip()
