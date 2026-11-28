import json
import math
import unittest
from pathlib import Path

import httpx
from server.agent.contract import lora_settings
from server.agent.decision import DecisionClient
from server.agent.scoring import LABEL_TOKENS, decision_from_scores

ROOT = Path(__file__).resolve().parents[1]
REQUEST = {
    "messages": [{"role": "user", "content": "Check my booking."}],
    "tools": [],
    "tool_choice": "auto",
    "parallel_tool_calls": False,
}


def response(scores, **extra):
    return {
        "content": "unrelated generated text",
        "tokens_evaluated": 3,
        "completion_probabilities": [
            {
                "top_logprobs": [
                    {"id": LABEL_TOKENS[label], "logprob": value}
                    for label, value in scores.items()
                ]
            }
        ],
        **extra,
    }


class DecisionTests(unittest.IsolatedAsyncioTestCase):
    async def classify(self, result, seen):
        def handler(request):
            if request.url.path == "/lora-adapters":
                return httpx.Response(200, json=[{"id": 7, "path": "/adapter.gguf"}])
            if request.url.path == "/tokenize":
                return httpx.Response(200, json={"tokens": [1, 2, 3]})
            if request.url.path != "/completion":
                raise AssertionError(request.url.path)
            body = json.loads(request.content)
            seen.append(body)
            return httpx.Response(200, json=result)

        client = DecisionClient(
            "http://localhost/v1",
            "/adapter.gguf",
            context_tokens=100,
            transport=httpx.MockTransport(handler),
        )
        try:
            return await client.classify(REQUEST)
        finally:
            await client.close()

    async def test_all_recorded_routes_use_raw_scores(self):
        rows = json.loads(
            (ROOT / "docs/evidence/classifier_predictions.json").read_text()
        )
        self.assertEqual(len(rows), 200)
        for row in rows:
            seen = []
            result = await self.classify(response(row["first_token_logprobs"]), seen)
            self.assertEqual(result.route, row["route"], row["id"])
            self.assertEqual(result.reason, "adapter_prediction")
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0]["n_predict"], 1)
            self.assertEqual(seen[0]["n_probs"], 125017)
            self.assertFalse(seen[0]["post_sampling_probs"])
            self.assertEqual(seen[0]["lora"], [{"id": 7, "scale": 1.0}])

    async def test_missing_score_fails_closed(self):
        result = await self.classify(response({"LOCAL": -1.0}), [])
        self.assertEqual(
            (result.route, result.reason), ("ESCALATE", "decision_unavailable")
        )

    async def test_truncated_or_unverified_input_fails_closed(self):
        for values in (
            {"truncated": True},
            {"tokens_evaluated": 2},
            {"tokens_evaluated": None},
        ):
            result = await self.classify(
                response({"LOCAL": -1.0, "ESCALATE": -2.0}, **values), []
            )
            self.assertEqual(result.reason, "decision_context_truncated")

    def test_tie_escalates(self):
        self.assertEqual(
            decision_from_scores(response({"LOCAL": -2.0, "ESCALATE": -2.0})).route,
            "ESCALATE",
        )

    def test_nonfinite_or_duplicate_scores_rejected(self):
        for value in (math.nan, math.inf, -math.inf, True, "-1"):
            with self.assertRaises(ValueError):
                decision_from_scores(response({"LOCAL": value, "ESCALATE": -2.0}))
        result = response({"LOCAL": -1.0, "ESCALATE": -2.0})
        result["completion_probabilities"][0]["top_logprobs"].append(
            {"id": 52, "logprob": -1.0}
        )
        with self.assertRaises(ValueError):
            decision_from_scores(result)

    def test_execution_disables_adapter(self):
        self.assertEqual(
            lora_settings(7, decision=False), {"lora": [{"id": 7, "scale": 0.0}]}
        )


if __name__ == "__main__":
    unittest.main()
