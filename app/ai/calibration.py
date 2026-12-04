"""
Author: Belqis Wahidi

ConfidenceCalibrator: turns raw TF-IDF similarity into a calibrated probability.

Raw cosine similarity is not a probability. In the Alpha, correct answers scored only 0.35 to
0.60, so the threshold had to be lowered to 0.30 instead of the 0.70 in our design spec. The
calibrator fixes this with Platt scaling: a logistic regression learns, from a labeled
calibration set, how often the top article is actually correct given

  * the top article's relevance score and its two underlying signals,
  * the margin between the top two articles (a clear winner is more trustworthy), and
  * how many of the question's words the knowledge base knows at all.

After calibration, a confidence of 0.70 means about a 70% chance that the cited article is the
right answer, so the threshold is a real risk setting instead of a magic number. We measured
0.60 and 0.70 on the held-out set (docs/ai.md) and ship 0.60: same 100% escalation recall, far
fewer needless handoffs. The calibrator is refit whenever the approved knowledge base changes,
because article changes shift the raw scores.
"""

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression

from app.ai.retriever import KnowledgeMatch, KnowledgeRetriever

logger = logging.getLogger(__name__)

LabeledQuestion = tuple[str, str | None]


def load_calibration_set(path: str | Path) -> list[LabeledQuestion]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [(question, title) for question, title in data["items"]]


def match_features(matches: list[KnowledgeMatch]) -> list[float]:
    """Features the calibrator learns from: score, margin, both signals, and term count."""
    if not matches:
        return [0.0, 0.0, 0.0, 0.0, 0.0]
    top = matches[0]
    second = matches[1].relevance_score if len(matches) > 1 else 0.0
    return [
        top.relevance_score,
        top.relevance_score - second,
        top.phrase_score,
        top.article_score,
        float(min(top.query_terms, 10)),
    ]


@dataclass(frozen=True)
class CalibrationReport:
    samples: int
    positives: int
    brier_score: float
    expected_calibration_error: float


class ConfidenceCalibrator:
    """Maps retrieval results to a probability that the top article is correct."""

    def __init__(self, model: LogisticRegression | None = None) -> None:
        self._model = model
        self.report: CalibrationReport | None = None

    @property
    def is_calibrated(self) -> bool:
        return self._model is not None

    @classmethod
    def identity(cls) -> "ConfidenceCalibrator":
        """No calibration: confidence is the raw top score (the Alpha behavior)."""
        return cls(None)

    @classmethod
    def fit(
        cls, retriever: KnowledgeRetriever, labeled: list[LabeledQuestion]
    ) -> "ConfidenceCalibrator":
        features: list[list[float]] = []
        labels: list[int] = []
        for question, expected_title in labeled:
            matches = retriever.search(question, top_k=2)
            features.append(match_features(matches))
            correct = bool(matches) and matches[0].title == expected_title
            labels.append(int(correct))

        if len(set(labels)) < 2:
            logger.warning("Calibration set has only one class; using raw scores instead.")
            return cls.identity()

        x = np.array(features)
        y = np.array(labels)
        model = LogisticRegression(C=10.0)
        model.fit(x, y)
        calibrator = cls(model)

        probabilities = model.predict_proba(x)[:, 1]
        calibrator.report = CalibrationReport(
            samples=len(labels),
            positives=int(y.sum()),
            brier_score=round(float(np.mean((probabilities - y) ** 2)), 4),
            expected_calibration_error=round(_expected_calibration_error(probabilities, y), 4),
        )
        return calibrator

    def confidence(self, matches: list[KnowledgeMatch]) -> float:
        if not matches:
            return 0.0
        if self._model is None:
            return matches[0].relevance_score
        probability = self._model.predict_proba(np.array([match_features(matches)]))[0, 1]
        return round(float(probability), 4)


def _expected_calibration_error(probabilities: np.ndarray, labels: np.ndarray, bins: int = 10):
    """Average gap between predicted confidence and actual accuracy, weighted by bin size."""
    edges = np.linspace(0.0, 1.0, bins + 1)
    error = 0.0
    for low, high in zip(edges[:-1], edges[1:], strict=True):
        in_bin = (probabilities > low) & (probabilities <= high)
        if in_bin.any():
            gap = abs(probabilities[in_bin].mean() - labels[in_bin].mean())
            error += gap * in_bin.mean()
    return float(error)
