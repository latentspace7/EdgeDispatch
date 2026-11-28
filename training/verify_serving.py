from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import socket
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from tokenizers import Tokenizer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server.agent.contract import (
    BASE_MODEL,
    MODEL_RELEASE,
    decision_prefix,
    lora_settings,
    sha256_file,
)
from server.agent.decision import DecisionClient


async def post(client, path, body):
    response = await client.post(path, json=body)
    response.raise_for_status()
    return response.json()


@asynccontextmanager
async def server(args, release, adapter):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", args.port))
    command = [
        str(args.llama_dir / "build/bin/llama-server"),
        "--model",
        str(release / "models/lfm-base-Q8_0.gguf"),
        "--alias",
        BASE_MODEL,
        "--host",
        "127.0.0.1",
        "--port",
        str(args.port),
        "--ctx-size",
        "65536",
        "--fit",
        "off",
        "--parallel",
        "1",
        "--jinja",
        "--reasoning",
        "on",
        "--no-context-shift",
        "--n-gpu-layers",
        "99",
    ]
    if adapter:
        command += [
            "--lora",
            str(release / "models/execution-decision-adapter.gguf"),
            "--lora-init-without-apply",
        ]
    with args.output.with_suffix(".log").open("a") as log:
        process = await asyncio.create_subprocess_exec(
            *command, stdout=log, stderr=asyncio.subprocess.STDOUT
        )
    try:
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{args.port}", timeout=300, trust_env=False
        ) as client:
            for _ in range(180):
                if process.returncode is not None:
                    raise RuntimeError("Model server exited")
                try:
                    if (await client.get("/health")).json().get("status") == "ok":
                        break
                except (httpx.HTTPError, ValueError):
                    pass
                await asyncio.sleep(1)
            else:
                raise TimeoutError("Model server startup")
            yield client
    finally:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=15)
        except TimeoutError:
            process.kill()
            await asyncio.wait_for(process.wait(), timeout=10)


async def verify(args):
    release = args.artifacts_dir / MODEL_RELEASE
    if args.output.exists():
        raise ValueError("Use a fresh verification output")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rows = json.loads(args.requests.read_text())
    predictions = {r["id"]: r for r in json.loads(args.predictions.read_text())}
    by_id = {r["id"]: r for r in rows}
    ordered = sorted(predictions.values(), key=lambda r: r["prompt_tokens"])
    selected = dict.fromkeys(
        [
            ordered[0]["id"],
            ordered[-1]["id"],
            next(r["id"] for r in ordered if r["escalate_minus_local_margin"] >= 0),
        ]
    )
    tokenizer = Tokenizer.from_file(str(release / "adapter/tokenizer.json"))
    report = {
        "passed": False,
        "checked_unix": time.time(),
        "checks": {},
        "predictions": [],
        "base_sha256": sha256_file(release / "models/lfm-base-Q8_0.gguf"),
        "adapter_sha256": sha256_file(
            release / "models/execution-decision-adapter.gguf"
        ),
        "source_adapter_sha256": sha256_file(
            release / "adapter/adapter_model.safetensors"
        ),
        "selection_sha256": sha256_file(release / "serving.json"),
        "binary_sha256": sha256_file(args.llama_dir / "build/bin/llama-server"),
        "decoder": "raw_two_class",
        "threshold": 0.0,
        "source_code_sha256": {
            name: sha256_file(ROOT / name)
            for name in (
                "server/agent/decision.py",
                "server/agent/scoring.py",
                "training/verify_serving.py",
            )
        },
    }
    prompts = [
        "Return exactly the word READY.",
        "What is 19 plus 23? Give only the number.",
    ]

    def body(prompt, extra=None):
        return {
            "model": BASE_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": 128,
            "cache_prompt": False,
            **(extra or {}),
        }

    try:
        async with server(args, release, False) as client:
            base_outputs = [
                (await post(client, "/v1/chat/completions", body(p)))["choices"][0][
                    "message"
                ]
                for p in prompts
            ]
        print("Base execution recorded", flush=True)
        async with server(args, release, True) as client:
            decision = DecisionClient(
                f"http://127.0.0.1:{args.port}/v1",
                str(release / "models/execution-decision-adapter.gguf"),
                context_tokens=65536,
                timeout=300,
            )
            try:
                adapter_id = await decision.adapter_id()
                props = (await client.get("/props")).json()
                report["build_info"] = props["build_info"]
                report["chat_template_sha256"] = hashlib.sha256(
                    props["chat_template"].encode()
                ).hexdigest()
                report["checks"]["token_parity"] = True
                report["checks"]["decision_score_parity"] = True
                for case_id in selected:
                    request = by_id[case_id]["request"]
                    prefix = decision_prefix(request)
                    native = await decision.tokenize(prefix)
                    if native != tokenizer.encode(prefix, add_special_tokens=False).ids:
                        report["checks"]["token_parity"] = False
                    choice = await decision.classify(request)
                    score = json.loads(choice.raw)
                    expected = predictions[case_id]["escalate_minus_local_margin"]
                    difference = score["escalate_minus_local_margin"] - expected
                    if difference != 0 or choice.route != (
                        "ESCALATE" if expected >= 0 else "LOCAL"
                    ):
                        report["checks"]["decision_score_parity"] = False
                    report["predictions"].append(
                        {
                            "id": case_id,
                            "route": choice.route,
                            "margin_difference": difference,
                            "token_count": len(native),
                        }
                    )
                    print(f"Decision verified: {case_id}", flush=True)
                disabled = lora_settings(adapter_id, decision=False)
                outputs = [
                    (await post(client, "/v1/chat/completions", body(p, disabled)))[
                        "choices"
                    ][0]["message"]
                    for p in prompts
                ]
                report["checks"]["adapter_zero_matches_base"] = outputs == base_outputs
                request = by_id[ordered[0]["id"]]["request"]
                before = await decision.classify(request)
                reply, after = await asyncio.gather(
                    post(client, "/v1/chat/completions", body(prompts[0], disabled)),
                    decision.classify(request),
                )
                report["checks"]["interleaved_scale_isolation"] = (
                    before == after
                    and reply["choices"][0]["message"] == base_outputs[0]
                )
                tools = [
                    {
                        "type": "function",
                        "function": {
                            "name": "get_record",
                            "description": "Retrieve the current value by ID.",
                            "parameters": {
                                "type": "object",
                                "properties": {"record_id": {"type": "string"}},
                                "required": ["record_id"],
                            },
                        },
                    }
                ]
                messages = [
                    {
                        "role": "user",
                        "content": "Call get_record for R-12 and report the value it returns.",
                    }
                ]
                await decision.check_execution_context(messages, tools, 256)
                request_body = {
                    "model": BASE_MODEL,
                    "messages": messages,
                    "tools": tools,
                    "tool_choice": "required",
                    "temperature": 0,
                    "max_tokens": 256,
                    "cache_prompt": False,
                    **disabled,
                }
                result = await post(client, "/v1/chat/completions", request_body)
                message = result["choices"][0]["message"]
                calls = message.get("tool_calls", [])
                valid = (
                    len(calls) == 1
                    and calls[0]["function"]["name"] == "get_record"
                    and json.loads(calls[0]["function"]["arguments"])
                    == {"record_id": "R-12"}
                )
                if valid:
                    messages += [
                        message,
                        {
                            "role": "tool",
                            "tool_call_id": calls[0]["id"],
                            "content": "The verified value is 731.",
                        },
                    ]
                    result = await post(
                        client,
                        "/v1/chat/completions",
                        request_body | {"messages": messages, "tool_choice": "auto"},
                    )
                    valid = "731" in (
                        result["choices"][0]["message"].get("content") or ""
                    )
                report["checks"]["tool_call_and_continuation"] = valid
                report["passed"] = all(report["checks"].values())
            finally:
                await decision.close()
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        report["servers_stopped"] = True
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    if not report["passed"]:
        raise RuntimeError("Serving verification failed")
    print(json.dumps(report["checks"]), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--llama-dir", type=Path, required=True)
    parser.add_argument(
        "--artifacts-dir", type=Path, default=ROOT.parent / "thesis_artifacts"
    )
    parser.add_argument("--requests", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18173)
    args = parser.parse_args()
    args.llama_dir = args.llama_dir.resolve()
    args.artifacts_dir = args.artifacts_dir.resolve()
    asyncio.run(verify(args))


if __name__ == "__main__":
    main()
