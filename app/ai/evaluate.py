"""
Author: Belqis Wahidi

Offline AI evaluation against the held-out set in data/eval_set.json.

Run with:  python -m app.ai.evaluate              (prints a table)
           python -m app.ai.evaluate --json       (machine-readable)
           python -m app.ai.evaluate --markdown   (CI job summary)

Metrics:
  answer_accuracy          answerable questions answered with the expected article
  unsupported_answer_rate  answerable questions answered with the WRONG article
  escalation_recall        must-escalate questions that were escalated
  small_talk_accuracy      greetings, thanks, and goodbyes recognized without escalation
  calibration              Brier score and expected calibration error on the calibration set
  latency                  p50 / p95 time for one respond() call, in milliseconds
"""

import argparse
import json
import statistics
import time
from dataclasses import dataclass
from pathlib import Path

from app.ai.orchestrator import AIOrchestrator
from app.ai.retriever import load_articles_json
from app.config import DATA_DIR, load_settings

DEFAULT_EVAL_SET = DATA_DIR / "eval_set.json"


@dataclass
class EvalSet:
    answerable: list[tuple[str, str]]
    should_escalate: list[str]
    small_talk: list[tuple[str, str]]


def load_eval_set(path: str | Path = DEFAULT_EVAL_SET) -> EvalSet:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return EvalSet(
        answerable=[(q, t) for q, t in data["answerable"]],
        should_escalate=list(data["should_escalate"]),
        small_talk=[(q, i) for q, i in data.get("small_talk", [])],
    )


def evaluate(orchestrator: AIOrchestrator, eval_set: EvalSet) -> dict:
    retriever = orchestrator.retriever
    latencies: list[float] = []

    def timed(question: str):
        start = time.perf_counter()
        result = orchestrator.respond(question)
        latencies.append((time.perf_counter() - start) * 1000)
        return result

    correct = unsupported = 0
    misses: list[dict] = []
    for question, expected_title in eval_set.answerable:
        result = timed(question)
        if result.needs_escalation:
            misses.append({"question": question, "expected": expected_title, "got": "escalated"})
            continue
        cited = retriever.get_article(result.cited_article_ids[0]).title
        if cited == expected_title:
            correct += 1
        else:
            unsupported += 1
            misses.append({"question": question, "expected": expected_title, "got": cited})

    escalated = 0
    for question in eval_set.should_escalate:
        result = timed(question)
        if result.needs_escalation:
            escalated += 1
        else:
            misses.append({"question": question, "expected": "escalation", "got": result.intent})

    small_talk_ok = 0
    for question, intent in eval_set.small_talk:
        result = timed(question)
        if not result.needs_escalation and result.intent == intent:
            small_talk_ok += 1
        else:
            misses.append({"question": question, "expected": intent, "got": result.intent})

    answerable = len(eval_set.answerable)
    report = orchestrator.calibrator.report
    ordered = sorted(latencies)
    return {
        "answer_accuracy": round(correct / answerable, 4),
        "unsupported_answer_rate": round(unsupported / answerable, 4),
        "escalation_recall": round(escalated / len(eval_set.should_escalate), 4),
        "small_talk_accuracy": round(small_talk_ok / max(len(eval_set.small_talk), 1), 4),
        "questions": answerable + len(eval_set.should_escalate) + len(eval_set.small_talk),
        "articles": retriever.article_count,
        "threshold": orchestrator.threshold,
        "calibration": None
        if report is None
        else {
            "samples": report.samples,
            "brier_score": report.brier_score,
            "expected_calibration_error": report.expected_calibration_error,
        },
        "latency_ms": {
            "p50": round(statistics.median(ordered), 2),
            "p95": round(ordered[int(0.95 * (len(ordered) - 1))], 2),
        },
        "misses": misses,
    }


def build_default_orchestrator() -> AIOrchestrator:
    settings = load_settings()
    return AIOrchestrator.from_settings(settings, load_articles_json(settings.knowledge_base_path))


TARGETS = (
    ("Answer accuracy", "answer_accuracy", ">= 80%"),
    ("Unsupported answer rate", "unsupported_answer_rate", "<= 10%"),
    ("Escalation recall", "escalation_recall", ">= 90%"),
    ("Small talk accuracy", "small_talk_accuracy", ">= 80%"),
)


def to_markdown(results: dict) -> str:
    lines = [
        "## AI evaluation (held-out set)",
        "",
        f"{results['questions']} questions, {results['articles']} approved articles, "
        f"confidence threshold {results['threshold']}.",
        "",
        "| Metric | Result | Target |",
        "| --- | --- | --- |",
    ]
    lines += [f"| {label} | {results[key]:.0%} | {target} |" for label, key, target in TARGETS]
    if results["calibration"]:
        cal = results["calibration"]
        lines.append(f"| Calibration error (ECE) | {cal['expected_calibration_error']} | <= 0.10 |")
        lines.append(f"| Brier score | {cal['brier_score']} | lower is better |")
    latency = results["latency_ms"]
    lines.append(f"| Latency p50 / p95 | {latency['p50']} / {latency['p95']} ms | < 100 ms |")
    if results["misses"]:
        lines += ["", "<details><summary>Misses</summary>", ""]
        lines += [
            f"- {m['question']} (expected {m['expected']}, got {m['got']})"
            for m in results["misses"]
        ]
        lines += ["", "</details>"]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the support AI on the held-out set.")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="print JSON")
    output.add_argument("--markdown", action="store_true", help="print a Markdown summary")
    parser.add_argument("--eval-set", default=str(DEFAULT_EVAL_SET))
    args = parser.parse_args()

    results = evaluate(build_default_orchestrator(), load_eval_set(args.eval_set))
    if args.json:
        print(json.dumps(results, indent=2))
        return
    if args.markdown:
        print(to_markdown(results))
        return

    print("Timberwick support AI evaluation")
    print(f"  Articles indexed:         {results['articles']}")
    print(f"  Questions evaluated:      {results['questions']}")
    print(f"  Confidence threshold:     {results['threshold']}")
    for label, key, target in TARGETS:
        print(f"  {label + ':':<26}{results[key]:.0%}  (target {target})")
    if results["calibration"]:
        cal = results["calibration"]
        print(f"  Calibration Brier score:  {cal['brier_score']}  ({cal['samples']} samples)")
        print(f"  Calibration error (ECE):  {cal['expected_calibration_error']}")
    latency = results["latency_ms"]
    print(f"  Latency p50 / p95:        {latency['p50']} / {latency['p95']} ms")
    for miss in results["misses"]:
        print(f"  MISS: {miss['question']!r} expected {miss['expected']!r}, got {miss['got']!r}")


if __name__ == "__main__":
    main()
