"""Pluggable language detection.

Defaults to pure-Python `py3langid` so Windows installs require no C++ toolchain.
Supports `fasttext` when explicitly configured in Linux/Docker environments.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


class LanguageDetector:
    """Detects ISO-639-1 language codes from extracted article text."""

    def __init__(self, backend: str = "py3langid") -> None:
        self._backend = backend

    def detect(self, text: str) -> str | None:
        sample = (text or "").strip()
        if len(sample) < 30:
            return None

        if self._backend == "fasttext":
            try:
                import fasttext  # type: ignore[import-not-found]
                import os

                model_path = os.environ.get("SAARTHI_FASTTEXT_MODEL_PATH", "lid.176.bin")
                model = fasttext.load_model(model_path)
                labels, _probs = model.predict(sample.replace("\n", " ")[:2000], k=1)
                if labels:
                    code = labels[0].replace("__label__", "").strip().lower()
                    return code[:3] if code.isalpha() else None
            except Exception as exc:
                logger.warning("fastText unavailable, falling back to py3langid", extra={"error": str(exc)})

        try:
            import py3langid

            lang, _score = py3langid.classify(sample[:4000])
            if isinstance(lang, str) and lang.isalpha() and 2 <= len(lang) <= 3:
                return lang.lower()
        except Exception as exc:
            logger.warning("Language detection failed", extra={"error": str(exc)})

        return None
