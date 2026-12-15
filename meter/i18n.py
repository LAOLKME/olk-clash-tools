"""Offline translations shared by the dashboard, tray and cleanup utility."""
import json
from pathlib import Path

LANGUAGES = ("en", "zh-CN")
ROOT = Path(__file__).resolve().parent.parent / "locales"
CATALOGS = {
    lang: json.loads((ROOT / (lang + ".json")).read_text(encoding="utf-8"))
    for lang in LANGUAGES
}


def translate(lang, key, **values):
    text = CATALOGS.get(lang, CATALOGS["en"]).get(key, CATALOGS["en"][key])
    return text.format(**{name: localize(value, lang) for name, value in values.items()})


class Message(str):
    """Keep the key of a long-lived status so language changes apply immediately."""

    def __new__(cls, key, **values):
        result = super().__new__(cls, translate("en", key, **values))
        result.key = key
        result.values = values
        return result


def localize(value, lang):
    if isinstance(value, Message):
        return translate(lang, value.key, **value.values)
    return value
