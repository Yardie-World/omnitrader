"""Financial sentiment analysis.

Uses FinBERT (``yiyanghkust/finbert-tone``) through ``transformers`` when the
optional ML extras are installed and a model is available; otherwise it falls
back to a dependency-free financial lexicon scorer.  The public API is stable
in both modes, so callers never branch on availability.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_POSITIVE = {
    "beat", "beats", "rise", "rises", "rally", "rallies", "growth", "upgrade",
    "upgraded", "positive", "win", "wins", "record", "surge", "surges", "gain",
    "gains", "bullish", "outperform", "strong", "profit", "profits", "boost",
    "beats", "expand", "expansion", "optimistic", "recover", "recovery", "raise",
    "raised", "higher", "upside", "breakout", "momentum", "approval",
}
_NEGATIVE = {
    "miss", "misses", "fall", "falls", "drop", "drops", "decline", "declines",
    "downgrade", "downgraded", "negative", "loss", "losses", "bearish", "weak",
    "cut", "cuts", "slump", "plunge", "plunges", "warning", "warns", "lawsuit",
    "investigation", "recession", "layoff", "layoffs", "default", "bankruptcy",
    "selloff", "sell-off", "lower", "downside", "risk", "concern", "concerns",
    "disappoint", "disappoints", "fear", "fears", "oversupply",
}
_NEGATORS = {"not", "no", "never", "without", "isn't", "aren't", "won't", "don't", "doesn't"}


class _LexiconSentiment:
    def analyze(self, text: str) -> Dict[str, Any]:
        tokens = re.findall(r"[a-z']+", text.lower())
        pos = neg = 0
        negated = False
        for i, tok in enumerate(tokens):
            if tok in _NEGATORS:
                negated = True
                continue
            if tok in _POSITIVE:
                if negated:
                    neg += 1
                else:
                    pos += 1
            elif tok in _NEGATIVE:
                if negated:
                    pos += 1
                else:
                    neg += 1
            negated = False
        total = pos + neg
        if total == 0:
            return {"label": "Neutral", "score": 0.5, "compound": 0.0}
        compound = (pos - neg) / total
        label = "Positive" if compound > 0.15 else "Negative" if compound < -0.15 else "Neutral"
        return {"label": label, "score": round(min(1.0, 0.5 + abs(compound) / 2), 4), "compound": round(compound, 4)}


class FinBERTPipeline:
    def __init__(self, model_name: str = "yiyanghkust/finbert-tone") -> None:
        self.model_name = model_name
        self._pipe = None
        self._tried = False
        self._fallback = _LexiconSentiment()
        self.backend = "lexicon"

    def _load(self):
        if self._tried:
            return self._pipe
        self._tried = True
        try:  # optional heavy dependency
            import torch  # noqa: F401
            from transformers import pipeline

            device = 0 if _torch_cuda() else -1
            self._pipe = pipeline(
                "sentiment-analysis",
                model=self.model_name,
                tokenizer=self.model_name,
                device=device,
                truncation=True,
                max_length=512,
            )
            self.backend = "finbert"
            logger.info("FinBERT loaded (%s)", self.model_name)
        except Exception as exc:
            logger.info("FinBERT unavailable (%s); using lexicon fallback", exc)
            self._pipe = None
        return self._pipe

    def analyze(self, texts: List[str]) -> List[Dict[str, Any]]:
        pipe = self._load()
        if pipe is None:
            return [{"text": t[:200], **self._fallback.analyze(t)} for t in texts]
        out = []
        for text, r in zip(texts, pipe(texts)):
            label = r["label"].capitalize()
            compound = _to_compound(label, float(r["score"]))
            out.append({"text": text[:200], "label": label, "score": round(float(r["score"]), 4), "compound": compound})
        return out

    def analyze_batch(self, headlines: List[str]) -> Dict[str, Any]:
        if not headlines:
            return {
                "total": 0, "positive": 0, "negative": 0, "neutral": 0,
                "average_compound": 0.0, "sentiment": "neutral", "details": [], "backend": self.backend,
            }
        results = self.analyze(headlines)
        pos = sum(1 for r in results if r["label"] == "Positive")
        neg = sum(1 for r in results if r["label"] == "Negative")
        neu = len(results) - pos - neg
        avg = sum(r["compound"] for r in results) / len(results)
        return {
            "total": len(results),
            "positive": pos,
            "negative": neg,
            "neutral": neu,
            "average_compound": round(avg, 4),
            "sentiment": "bullish" if avg > 0.2 else "bearish" if avg < -0.2 else "neutral",
            "details": results,
            "backend": self.backend,
        }

    def analyze_text(self, text: str) -> Dict[str, Any]:
        return self.analyze([text])[0]


def _torch_cuda() -> bool:
    try:
        import torch

        return torch.cuda.is_available()
    except Exception:
        return False


def _to_compound(label: str, score: float) -> float:
    if label == "Positive":
        return round(score, 4)
    if label == "Negative":
        return round(-score, 4)
    return 0.0


_pipeline_singleton: Optional[FinBERTPipeline] = None


def get_pipeline() -> FinBERTPipeline:
    global _pipeline_singleton
    if _pipeline_singleton is None:
        _pipeline_singleton = FinBERTPipeline()
    return _pipeline_singleton
