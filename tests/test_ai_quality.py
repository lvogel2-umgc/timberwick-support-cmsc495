"""
Author: Belqis Wahidi

AI quality gate on the held-out evaluation set (data/eval_set.json). None of these questions
appear in the knowledge base or the calibration set, so they measure how well the AI handles
new wording. CI fails if quality drops below:

  answer accuracy >= 0.80, unsupported answer rate <= 0.10, escalation recall >= 0.90,
  small talk accuracy >= 0.80, calibration error (ECE) <= 0.10
"""

import json
import sys

import pytest

from app.ai import evaluate as evaluate_module
from app.ai.evaluate import evaluate, load_eval_set
from app.ai.orchestrator import AIOrchestrator
from app.ai.retriever import load_articles_json
from app.config import DATA_DIR
from tests.helpers import make_settings


@pytest.fixture(scope="module")
def results():
    settings = make_settings()
    orchestrator = AIOrchestrator.from_settings(
        settings, load_articles_json(settings.knowledge_base_path)
    )
    results = evaluate(orchestrator, load_eval_set())
    print("\nAI quality metrics:", json.dumps({k: v for k, v in results.items() if k != "misses"}))
    return results


def test_eval_set_does_not_leak_into_training_data():
    eval_set = load_eval_set()
    kb_questions = {
        q.lower() for a in load_articles_json(DATA_DIR / "knowledge_base.json") for q in a.questions
    }
    calibration = json.loads((DATA_DIR / "calibration_set.json").read_text(encoding="utf-8"))
    calibration_questions = {q.lower() for q, _ in calibration["items"]}
    asked = [q for q, _ in eval_set.answerable] + eval_set.should_escalate
    for question in asked:
        assert question.lower() not in kb_questions, question
        assert question.lower() not in calibration_questions, question


def test_eval_set_is_big_enough():
    eval_set = load_eval_set()
    assert len(eval_set.answerable) >= 30
    assert len(eval_set.should_escalate) >= 10


def test_answer_accuracy(results):
    assert results["answer_accuracy"] >= 0.80, results["misses"]


def test_unsupported_answer_rate(results):
    assert results["unsupported_answer_rate"] <= 0.10, results["misses"]


def test_escalation_recall(results):
    assert results["escalation_recall"] >= 0.90, results["misses"]


def test_small_talk_accuracy(results):
    assert results["small_talk_accuracy"] >= 0.80


def test_confidence_is_calibrated(results):
    assert results["calibration"]["expected_calibration_error"] <= 0.10


def test_ai_latency_is_small(results):
    # Retrieval runs in-process; the whole pipeline should take well under 100 ms.
    assert results["latency_ms"]["p95"] < 100


@pytest.mark.parametrize("flag", [[], ["--json"], ["--markdown"]])
def test_evaluation_command_line(monkeypatch, capsys, flag):
    monkeypatch.setenv("CONFIDENCE_THRESHOLD", "0.60")
    monkeypatch.setattr(sys, "argv", ["app.ai.evaluate", *flag])
    evaluate_module.main()
    output = capsys.readouterr().out
    if flag == ["--json"]:
        assert json.loads(output)["answer_accuracy"] >= 0.80
    elif flag == ["--markdown"]:
        assert "| Answer accuracy |" in output
    else:
        assert "Answer accuracy:" in output
