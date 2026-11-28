from __future__ import annotations

import json
import math
from typing import Any

from .contract import Decision, lora_settings

LABEL_TOKENS = {"LOCAL": 52, "ESCALATE": 52601}
VOCABULARY_SIZE = 125017
DECISION_THRESHOLD = 0.0


def score_request(tokens: list[int], adapter_id: int) -> dict[str, Any]:
    return {
        "prompt": tokens,
        "n_predict": 1,
        "temperature": 0,
        "repeat_penalty": 1.1,
        "repeat_last_n": len(tokens) + 6,
        "stream": False,
        "stop": ["<|im_end|>"],
        "cache_prompt": False,
        "n_probs": VOCABULARY_SIZE,
        "post_sampling_probs": False,
        **lora_settings(adapter_id, decision=True),
    }


def decision_from_scores(result: dict[str, Any]) -> Decision:
    entries = result.get("completion_probabilities")
    if not isinstance(entries, list) or not entries or not isinstance(entries[0], dict):
        raise ValueError("Missing first-token scores")
    values = entries[0].get("top_logprobs")
    if not isinstance(values, list):
        raise TypeError("Missing label scores")
    scores = {}
    for label, token in LABEL_TOKENS.items():
        matches = [x for x in values if isinstance(x, dict) and x.get("id") == token]
        if len(matches) != 1:
            raise ValueError("Missing or duplicated decision token")
        value = matches[0].get("logprob")
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("Invalid decision score")
        scores[label] = float(value)
    margin = scores["ESCALATE"] - scores["LOCAL"]
    if not math.isfinite(margin):
        raise ValueError("Invalid decision margin")
    return Decision(
        "ESCALATE" if margin >= DECISION_THRESHOLD else "LOCAL",
        "adapter_prediction",
        json.dumps(
            {
                "decoder": "raw_two_class",
                "first_token_logprobs": scores,
                "escalate_minus_local_margin": margin,
                "threshold": DECISION_THRESHOLD,
            },
            separators=(",", ":"),
        ),
    )
