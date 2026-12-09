import os
from functools import lru_cache
from html import unescape

import requests
from langdetect import DetectorFactory, LangDetectException, detect

DetectorFactory.seed = 0


@lru_cache(maxsize=256)
def description_language(text):
    if not text:
        return ""
    try:
        return detect(text)
    except LangDetectException:
        return ""


def chunks(text):
    current = ""
    for word in text.split():
        if len(word.encode()) > 490:
            raise ValueError("Text kann nicht in sinnvolle Segmente geteilt werden.")
        proposed = f"{current} {word}".strip()
        if len(proposed.encode()) > 490:
            yield current
            current = word
        else:
            current = proposed
    if current:
        yield current


def german_translation(text, source):
    if not text or source == "de":
        return text
    key = os.getenv("DEEPL_API_KEY", "").strip()
    if key:
        host = "https://api-free.deepl.com" if key.endswith(":fx") else "https://api.deepl.com"
        response = requests.post(host + "/v2/translate", timeout=(3, 8),
                                 headers={"Authorization": "DeepL-Auth-Key " + key},
                                 json={"text": [text], "target_lang": "DE"})
        response.raise_for_status()
        return response.json()["translations"][0]["text"].strip()
    if not source:
        raise ValueError("Sprache konnte nicht erkannt werden.")
    result = []
    for paragraph in text.splitlines():
        translated = []
        for segment in chunks(paragraph):
            response = requests.get("https://api.mymemory.translated.net/get", timeout=(3, 5),
                                    params={"q": segment, "langpair": source + "|de"})
            response.raise_for_status()
            body = response.json()
            if str(body.get("responseStatus")) != "200":
                raise ValueError("Übersetzungsdienst vorübergehend nicht verfügbar.")
            translated.append(unescape(body["responseData"]["translatedText"]))
        result.append(" ".join(translated))
    translation = "\n".join(result).strip()
    if not translation or description_language(translation) not in {"de", ""}:
        raise ValueError("Die deutsche Übersetzung konnte nicht erstellt werden.")
    return translation
