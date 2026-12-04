"""
Author: Belqis Wahidi

IntentDetector: works out what kind of message the customer sent before any answer is chosen.

Two layers, checked in order:

1. Reviewed rules (data/escalation_rules.json). Regular expressions for the cases that must
   never be missed, such as asking for a person or for an account change. Rules live in a
   config file instead of code, so changing them is a reviewed data change with a test.
2. A small scikit-learn classifier (data/intent_examples.json) that catches new phrasings the
   rules miss, such as "is there anyone real I can chat with". It only counts when it is
   confident; otherwise the message is treated as a normal help question.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline

# Rule intents are checked in this order, so an escalation always wins over personal lookups.
RULE_PRIORITY = ("agent_request", "account_change", "order_status", "rewards_balance")
SMALL_TALK = frozenset({"greeting", "thanks", "goodbye"})
QUESTION = "question"


@dataclass(frozen=True)
class IntentResult:
    intent: str
    confidence: float
    source: str  # "rule", "model", or "default"


def load_rules(path: str | Path) -> dict[str, list[str]]:
    return json.loads(Path(path).read_text(encoding="utf-8"))["rules"]


def load_examples(path: str | Path) -> dict[str, list[str]]:
    return json.loads(Path(path).read_text(encoding="utf-8"))["examples"]


class IntentDetector:
    def __init__(
        self,
        rules: dict[str, list[str]],
        examples: dict[str, list[str]] | None = None,
        model_threshold: float = 0.55,
    ) -> None:
        unknown = set(rules) - set(RULE_PRIORITY)
        if unknown:
            raise ValueError(f"Unknown rule intents: {sorted(unknown)}")
        self._rules = {
            intent: [re.compile(pattern, re.IGNORECASE) for pattern in rules.get(intent, [])]
            for intent in RULE_PRIORITY
        }
        self._threshold = model_threshold
        self._model: Pipeline | None = None
        if examples:
            self._model = self._train(examples)

    @classmethod
    def from_files(cls, rules_path: str | Path, examples_path: str | Path | None = None):
        examples = load_examples(examples_path) if examples_path else None
        return cls(load_rules(rules_path), examples)

    @staticmethod
    def _train(examples: dict[str, list[str]]) -> Pipeline:
        texts: list[str] = []
        labels: list[str] = []
        for intent, phrases in examples.items():
            texts.extend(phrases)
            labels.extend([intent] * len(phrases))
        model = Pipeline(
            [
                (
                    "features",
                    FeatureUnion(
                        [
                            ("words", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)),
                            (
                                "chars",
                                TfidfVectorizer(
                                    analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True
                                ),
                            ),
                        ]
                    ),
                ),
                ("classifier", LogisticRegression(C=8.0, max_iter=2000)),
            ]
        )
        model.fit(texts, labels)
        return model

    def matches_rule(self, text: str, intent: str) -> bool:
        return any(pattern.search(text) for pattern in self._rules.get(intent, []))

    def detect(self, text: str) -> IntentResult:
        for intent in RULE_PRIORITY:
            if self.matches_rule(text, intent):
                return IntentResult(intent, 1.0, "rule")

        if self._model is not None:
            probabilities = self._model.predict_proba([text])[0]
            best = int(probabilities.argmax())
            intent = str(self._model.classes_[best])
            confidence = float(probabilities[best])
            if intent != QUESTION and confidence >= self._threshold:
                return IntentResult(intent, round(confidence, 4), "model")

        return IntentResult(QUESTION, 0.0, "default")
