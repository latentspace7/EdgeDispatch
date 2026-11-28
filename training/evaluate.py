from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from pathlib import Path

ARTIFACTS = Path(__file__).resolve().parents[2] / "thesis_artifacts"
EVIDENCE = Path(__file__).resolve().parents[1] / "docs/evidence"
PACKAGE_SHA256 = "82c0ecc6909699ea066498d1d11fe02f0bb81e4bfe41c4e9f2dc757f8bbb0132"
CLASSIFIER_SHA256 = "9714d74908d141a77c311957fb696c12bf105a1d142210babfc66dd9db81cd76"
ROUTES = {"LOCAL", "ESCALATE"}


def read(path: Path, expected: str | None = None):
    data = path.read_bytes()
    if expected and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Evidence checksum changed: {path}")
    return json.loads(data)


def reference_classifier_results(artifacts: Path) -> dict:
    pairs = read(artifacts / "classifier/pairs.json", CLASSIFIER_SHA256)
    if len(pairs) != 200 or len({row["id"] for row in pairs}) != 200:
        raise ValueError("Expected 200 distinct prospective classifier decisions")
    scored = [row for row in pairs if row["target"] in ROUTES]
    confusion = Counter((row["target"], row["route"]) for row in scored)
    tp, fn = confusion["ESCALATE", "ESCALATE"], confusion["ESCALATE", "LOCAL"]
    tn, fp = confusion["LOCAL", "LOCAL"], confusion["LOCAL", "ESCALATE"]
    if (tp, fn, tn, fp) != (100, 11, 49, 37):
        raise ValueError("Saved classifier decisions no longer match the thesis")
    return {
        "attempted": len(pairs),
        "scored": len(scored),
        "unresolved": len(pairs) - len(scored),
        "confusion": {f"{a} -> {b}": n for (a, b), n in sorted(confusion.items())},
        "accuracy": (tp + tn) / len(scored),
        "balanced_accuracy": (tp / (tp + fn) + tn / (tn + fp)) / 2,
        "escalate_precision": tp / (tp + fp),
        "escalate_recall": tp / (tp + fn),
        "escalate_f1": 2 * tp / (2 * tp + fp + fn),
        "local_recall": tn / (tn + fp),
        "hf_gguf_agreement": sum(row["hf_prediction"] == row["route"] for row in pairs),
    }


def classifier_results(artifacts: Path, evidence: Path = EVIDENCE) -> dict:
    manifest = read(evidence / "classifier_manifest.json")
    pairs = read(
        evidence / "classifier_predictions.json", manifest["predictions_sha256"]
    )
    if (
        len(pairs) != 200
        or len({row["id"] for row in pairs}) != 200
        or manifest["primary_decoder"] != "raw_two_class"
        or manifest["threshold"] != 0.0
        or manifest["selection_split"] != "development"
        or manifest["reference_labels_sha256"] != CLASSIFIER_SHA256
    ):
        raise ValueError("Invalid classifier evidence identity")
    references = {
        r["id"]: r for r in read(artifacts / "classifier/pairs.json", CLASSIFIER_SHA256)
    }
    source_dir = artifacts / "releases/lfm2.5-decision-epoch4/evaluation"
    source = {
        r["id"]: r
        for r in read(
            source_dir / "predictions.json", manifest["source_predictions_sha256"]
        )
    }
    if set(source) != set(references):
        raise ValueError("Source evaluation request IDs differ from the reference set")
    for row in pairs:
        receipt = read(
            source_dir / "decisions" / (row["id"] + ".json"), row["receipt_sha256"]
        )
        if receipt != source[row["id"]] or any(
            row[key] != receipt[key]
            for key in ("first_token_logprobs", "prefix_sha256", "token_parity")
        ):
            raise ValueError("Prediction differs from its native inference receipt")
        if row["target"] != references[row["id"]]["target"] or not row["token_parity"]:
            raise ValueError("Label or token parity mismatch")
        scores = row["first_token_logprobs"]
        if set(scores) != ROUTES or not all(
            type(v) in (int, float) and math.isfinite(v) for v in scores.values()
        ):
            raise ValueError("Invalid label scores")
        expected = "ESCALATE" if scores["ESCALATE"] >= scores["LOCAL"] else "LOCAL"
        if row["route"] != expected:
            raise ValueError("Decision differs from frozen scoring rule")
    scored = [r for r in pairs if r["target"] in ROUTES]
    confusion = Counter((r["target"], r["route"]) for r in scored)
    tp, fn = confusion["ESCALATE", "ESCALATE"], confusion["ESCALATE", "LOCAL"]
    tn, fp = confusion["LOCAL", "LOCAL"], confusion["LOCAL", "ESCALATE"]
    return {
        "attempted": len(pairs),
        "scored": len(scored),
        "unresolved": len(pairs) - len(scored),
        "correct": tp + tn,
        "confusion": {f"{a} -> {b}": n for (a, b), n in sorted(confusion.items())},
        "accuracy": (tp + tn) / len(scored),
        "balanced_accuracy": (tp / (tp + fn) + tn / (tn + fp)) / 2,
        "escalate_precision": tp / (tp + fp),
        "escalate_recall": tp / (tp + fn),
        "escalate_f1": 2 * tp / (2 * tp + fp + fn),
        "local_recall": tn / (tn + fp),
        "local_precision": tn / (tn + fn),
        "false_escalations": fp,
        "missed_failures": fn,
        "invalid": sum(r["route"] not in ROUTES for r in pairs),
        "evaluation_set": manifest["evaluation_set"],
        "fresh_independent_test": manifest["fresh_independent_test"],
        "adapter_sha256": manifest["adapter_sha256"],
        "decoder": manifest["primary_decoder"],
        "threshold": manifest["threshold"],
    }


def answer_results(artifacts: Path) -> dict:
    evaluation = artifacts / "evaluation"
    manifest = read(evaluation / "evals/package_manifest.json", PACKAGE_SHA256)
    entries = {row["destination"]: row for row in manifest["copied_files"]}
    paths = sorted((evaluation / "evals/records").glob("*.json"))
    records = [
        read(path, entries[str(path.relative_to(evaluation))]["sha256"])
        for path in paths
    ]
    if len(records) != 150 or len({(row["id"], row["arm"]) for row in records}) != 150:
        raise ValueError("Expected 150 distinct question/condition records")
    expected = read(
        evaluation / "evals/results.json", entries["evals/results.json"]["sha256"]
    )["combined50"]["conditions"]
    results = {}
    for arm in ("always_local", "always_remote", "edgedispatch"):
        rows = [row for row in records if row["arm"] == arm]
        if len(rows) != 50:
            raise ValueError(f"Expected 50 questions for {arm}")
        result = {
            "attempts": len(rows),
            "completed": sum(row["status"] == "completed" for row in rows),
        }
        for metric in ("correctness", "faithfulness"):
            scores = [row["scores"][metric] for row in rows]
            scored = [score for score in scores if score["status"] == "scored"]
            result[metric] = {
                "passed": sum(score["score"] == 1 for score in scored),
                "scored": len(scored),
            }
            if any(
                result[metric][key] != expected[arm][metric][key]
                for key in result[metric]
            ):
                raise ValueError(f"Saved {arm} {metric} differs from recorded results")
        result["execution_api_cost_usd"] = sum(
            row["execution_cost_usd"] for row in rows
        )
        if any(result[key] != expected[arm][key] for key in ("attempts", "completed")):
            raise ValueError(f"Saved {arm} delivery differs from recorded results")
        if not math.isclose(
            result["execution_api_cost_usd"],
            expected[arm]["execution_api_cost_usd"],
            abs_tol=1e-10,
        ):
            raise ValueError(f"Saved {arm} cost differs from recorded results")
        results[arm] = result
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifacts-dir", type=Path, default=ARTIFACTS)
    args = parser.parse_args()
    print(
        json.dumps(
            {
                "classifier": classifier_results(args.artifacts_dir),
                "reference_classifier": reference_classifier_results(
                    args.artifacts_dir
                ),
                "answer_quality": answer_results(args.artifacts_dir),
                "answer_quality_identity": {
                    "adapter_sha256": "48da04a37b522c4aff20f05c35c347a35d8ae863f6dcbfcf06b36f3b7cb973ca",
                    "classifier_predictions_sha256": CLASSIFIER_SHA256,
                },
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
