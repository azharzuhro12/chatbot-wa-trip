from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.config import PROJECT_ROOT
from app.pii import mask_pii
from app.rag import answer_question

EVAL_DIR = PROJECT_ROOT / "eval"
QUESTIONS_PATH = EVAL_DIR / "questions.json"
RESULTS_PATH = EVAL_DIR / "results.json"


def _normalize_match(text: str) -> str:
    return text.lower().replace("–", "-").replace("—", "-")


def _keyword_matches(expected: str | list[str], norm_answer: str) -> bool:
    if isinstance(expected, list):
        return any(_normalize_match(opt) in norm_answer for opt in expected)
    return _normalize_match(expected) in norm_answer


def run_evaluation(
    questions_path: Path = QUESTIONS_PATH,
    results_path: Path = RESULTS_PATH,
) -> dict[str, Any]:
    questions = json.loads(questions_path.read_text(encoding="utf-8"))

    doc_total = 0
    doc_passed = 0
    oos_total = 0
    oos_passed = 0
    latencies: list[int] = []
    total_cost_usd = 0.0
    details: list[dict[str, Any]] = []

    for item in questions:
        qid = item["id"]
        question = mask_pii(item["question"])
        expect_fallback = bool(item.get("expect_fallback", False))
        expected_keywords = item.get("expected_keywords") or []

        result = answer_question(question, history=None, use_cache=False)
        latencies.append(result.latency_ms)
        total_cost_usd += result.cost_usd

        norm_answer = _normalize_match(result.answer)

        if expect_fallback:
            oos_total += 1
            passed = result.is_fallback
            if passed:
                oos_passed += 1
        else:
            doc_total += 1
            kw_ok = all(_keyword_matches(kw, norm_answer) for kw in expected_keywords)
            passed = (not result.is_fallback) and kw_ok
            if passed:
                doc_passed += 1

        details.append(
            {
                "id": qid,
                "category": item.get("category"),
                "question": item["question"],
                "passed": passed,
                "is_fallback": result.is_fallback,
                "top_score": round(result.top_score, 4),
                "sources": result.sources,
                "latency_ms": result.latency_ms,
                "cost_usd": round(result.cost_usd, 6),
                "answer": result.answer,
            }
        )

    accuracy = (doc_passed / doc_total) if doc_total else 0.0
    oos_rejection_rate = (oos_passed / oos_total) if oos_total else 0.0
    avg_latency_ms = (sum(latencies) / len(latencies)) if latencies else 0.0

    summary = {
        "accuracy": round(accuracy, 4),
        "documentary_passed": doc_passed,
        "documentary_total": doc_total,
        "oos_rejection_rate": round(oos_rejection_rate, 4),
        "oos_passed": oos_passed,
        "oos_total": oos_total,
        "avg_latency_ms": round(avg_latency_ms, 2),
        "total_cost_usd": round(total_cost_usd, 6),
        "details": details,
    }

    results_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary


if __name__ == "__main__":
    report = run_evaluation()
    print(
        f"Documentary Accuracy: {report['accuracy'] * 100:.1f}% "
        f"({report['documentary_passed']}/{report['documentary_total']})"
    )
    print(
        f"OOS/Injection Rejection: {report['oos_rejection_rate'] * 100:.1f}% "
        f"({report['oos_passed']}/{report['oos_total']})"
    )
    print(f"Avg Latency: {report['avg_latency_ms']:.2f} ms")
    print(f"Total Cost: ${report['total_cost_usd']:.6f}")
    print(f"Saved detailed results to {RESULTS_PATH}")

