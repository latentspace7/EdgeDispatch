# Reproducing the final experiment

The execution-decision LoRA uses four epochs on 1,020 training examples and
199 development examples. Its objective is class-weighted binary first-token
cross entropy plus 0.1 times the remaining assistant-suffix loss. Inference
compares raw LOCAL/ESCALATE scores at threshold zero. The adapter is disabled
while the base model executes local tasks.

The datasets, selected adapter, original source snapshots and recorded evaluations
live in the sibling `../thesis_artifacts/` directory. They are excluded from the
application repository. The artifact package must be available locally before
running these commands from the repository root.

## Inspect the recorded results

```bash
python3 training/evaluate.py
```

This verifies the saved prediction hashes and original reference labels, then
recomputes the 164/197 classifier result and the separately identified recorded
50-question, 150-attempt answer evaluation. It makes no model or provider calls
and needs only Python. Use `--artifacts-dir PATH` for another artifact location.
Classifier predictions and their model identities are in `docs/evidence/`.
The complete native inference receipts are under
`releases/lfm2.5-decision-epoch4/evaluation/` in the local artifact bundle;
the evaluator verifies their hashes and scores against the published records.
The historical set was examined previously; these single-seed results are not
a fresh independent test.

## Train the fresh adapter

The training environment is separate from the FastAPI application. Install the
GPU dependencies on a machine with one CUDA GPU:

```bash
uv sync --project training --locked --extra gpu
```

Use the pinned Hugging Face snapshot of `LiquidAI/LFM2.5-2.6B` at revision
`a4e00e83c0979ee9deb88d04b6360599fa956656`. `MODEL_SNAPSHOT` must point to its
`snapshots/<revision>` directory. Validate complete input/tokenizer identities,
then probe training and development memory before running four epochs:

```bash
uv run --project training --locked --extra gpu training/train.py
uv run --project training --locked --extra gpu training/train.py \
  --model-dir "$MODEL_SNAPSHOT" --output ../thesis_artifacts/memory-probe \
  --memory-probe
uv run --project training --locked --extra gpu training/train.py \
  --model-dir "$MODEL_SNAPSHOT" --output ../thesis_artifacts/reproduction \
  --memory-report ../thesis_artifacts/memory-probe/memory_probe.json \
  --execute-training
```

Each output directory must be new. The trainer uses seed 424244, balanced class
weights, rank 8 / alpha 16 / dropout 0.05, batch one with accumulation 16, LR
5e-5, 10% warmup and linear decay. The final accumulation group contains twelve
examples. Every full prefix enters the model; only the five supervised suffix
positions require vocabulary projections. No packing or truncation is allowed.
The memory probe allocates optimizer state without saving a trained adapter.

`selection.json` chooses the highest development accuracy, then balanced
accuracy, subject to failure recall >= 0.60, LOCAL recall >= 0.50 and zero
invalid decisions. Ties favor earlier epochs. Historical data never enters
training or checkpoint selection. Native inference is verified separately
because GPU BF16 and native scores can differ.

The selected local bundle is `releases/lfm2.5-decision-epoch4/` under the artifact
directory. Base weights, the original artifact package and all training
checkpoints remain outside Git. The GPU dependencies are pinned to the recorded
training versions; PyTorch 2.8.0 uses CUDA 12.8 on the Linux training platform.

## Checks

```bash
uv run --locked --extra dev python -m unittest training.test_decision
uv run --locked --project training --extra gpu python -m unittest training.test_loss
```

The decision checks replay all 200 saved score pairs through the application
client and exercise missing scores, invalid scores, truncation and adapter
isolation. The loss checks cover binary and suffix gradients, class weights
and the final accumulation group.

Run native verification with the recorded llama.cpp build and the frozen
development request/prediction files from the artifact package:

```bash
uv run --locked --project training --extra verification training/verify_serving.py \
  --llama-dir "$LLAMA_DIR" \
  --requests "$DEVELOPMENT_REQUESTS" \
  --predictions "$DEVELOPMENT_PREDICTIONS" \
  --output "$VERIFICATION_OUTPUT"
```

Set `DEVELOPMENT_REQUESTS` and `DEVELOPMENT_PREDICTIONS` to
`evaluation/development_requests.json` and `evaluation/development_predictions.json`
within that release. Set `LLAMA_DIR` to the recorded llama.cpp checkout and
`VERIFICATION_OUTPUT` to a new report filename.

The request file is an array of `{id, request}` records. The prediction file
contains `id`, `prompt_tokens` and `escalate_minus_local_margin`. The verifier
selects short and long prefixes plus an ESCALATE case, checks exact score and
token parity, and tests adapter-disabled answers and a tool continuation. Use
a fresh output path; this command does not replace the accepted serving report.
