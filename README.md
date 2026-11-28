<p align="center">
  <img src="docs/assets/edgedispatch.svg" alt="EdgeDispatch" width="100%" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/React-TypeScript-61DAFB?logo=react&logoColor=111827" alt="React and TypeScript" />
  <img src="https://img.shields.io/badge/FastAPI-Pydantic-009688?logo=fastapi&logoColor=white" alt="FastAPI and Pydantic" />
  <img src="https://img.shields.io/badge/Inference-llama.cpp-A78BFA" alt="llama.cpp inference" />
</p>

<p align="center">
  <a href="docs/thesis.pdf"><strong>Read the thesis</strong></a> ·
  <a href="https://huggingface.co/latentspace7">🤗 Hugging Face</a> ·
  <a href="#demo">Demo</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#run-locally">Run locally</a> ·
  <a href="training/README.md">Training & evaluation</a>
</p>

## About the thesis

EdgeDispatch is a local-first agent system that decides whether to handle a request locally or send it to a remote model.

I trained an execution-decision LoRA adapter on **LFM2.5-2.6B** using **1,020 contexts from 210 airline support conversations**. The labels came from reviewed local execution outcomes. After four epochs of training, the adapter predicts `LOCAL` or `ESCALATE` from the request and conversation context. It is disabled during local task execution. Both local and remote models use the same MCP tools and conversation history.

The thesis compares local-only, remote-only and adaptive execution on classification accuracy, answer quality and remote API cost.

**Dolwin Fernandes · Master of Artificial Intelligence · La Trobe University · October 2026**
Supervisor: Dr. Phu Lai · [Completed thesis (PDF)](docs/thesis.pdf)

## Demo

![EdgeDispatch demo](docs/assets/edgedispatch-demo.gif)

## Ongoing improvement

After the thesis experiment, I improved execution-decision accuracy from **75.63% (149/197)** to **83.25% (164/197)** on the same historical evaluation set. The base model, training data, labels, splits and prompt were unchanged.

I removed a repetition penalty that could disadvantage LOCAL during inference and trained a new adapter using standard class-weighted cross entropy on the LOCAL-versus-ESCALATE decision. Tokenisation remained unchanged.

In this cross-entropy-only follow-up, unnecessary escalations decreased from **37 to 17**, while missed local failures increased from **11 to 16**.

## Original thesis results

| Measurement | Reported result |
| --- | --- |
| Execution-decision accuracy | **149/197 · 75.63%** |
| Mixed-workload requests completed locally | **26/50 · 52%** |
| Mixed-workload answer delivery | **50/50** |
| Correctness / faithfulness judge passes | **46/50 · 92%** / **47/50 · 94%** |
| Remote execution API-cost reduction | **13.74%** relative to remote-only |

Classifier accuracy covers 197 resolved cases from 200 requests. Answer quality and cost were measured on a separate 50-question workload using the original adapter. The cost reduction covers remote execution API charges only.

[Recorded results](docs/evidence/results.json) · [Training and evaluation](training/README.md)

## Architecture

```mermaid
flowchart LR
    UI[React interface] --> API[FastAPI]
    API --> D{Local execution decision<br/>LFM2.5 + LoRA enabled}
    D -->|LOCAL| L[Local executor<br/>LoRA disabled]
    D -->|ESCALATE| R[Remote executor]
    L <--> MCP[MCP tools<br/>Bookings · Policies · Support CRM]
    R <--> MCP
    classDef local fill:#d1fae5,stroke:#059669,color:#064e3b
    classDef remote fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef decision fill:#ede9fe,stroke:#7c3aed,color:#4c1d95
    class D decision
    class L,MCP local
    class R remote
```

The backend manages tool calls and conversation history. Three MCP servers provide read-only access to synthetic booking, policy and support data.

[Editable harness diagram](docs/figures/harness_flow.drawio) · [Capability-assessment diagram](docs/figures/capability_assessment.drawio)

## Run locally

Requires **Python 3.12+**, **uv**, **Node 22.13+ or 24+**, **Docker**, a compatible **llama.cpp** build and the separate [model files](docs/configuration.md#model-files).

From the **EdgeDispatch** repository root:

```bash
uv sync --locked --extra dev
cp -n .env.example .env
docker compose up -d redis
```

In `.env`, set `OPENAI_API_KEY`, `EDGE_HIGH_END_MODEL_NAME` and `EDGE_ARTIFACTS_DIR`. The example uses `gpt-5.6-luna` and model artefacts in `../thesis_artifacts`.

Start each process in its own terminal:

**Local model** — from the repository root:

```bash
uv run --locked --env-file .env python -m server.agent.serving --llama-dir ../llama.cpp
```

**Backend** — from the repository root, with one worker:

```bash
uv run --locked --env-file .env uvicorn server.main:app --host 127.0.0.1 --port 8000
```

**Frontend:**

```bash
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --strictPort
```

Open [the app](http://127.0.0.1:5173). Check **Settings & connections** for service status. The backend starts the MCP servers automatically.

Chats default to **Stay remote after escalation**. Select **Classify every new request** to reassess each turn. See [configuration](docs/configuration.md) for other settings.

Keep services bound to localhost. Escalation sends the relevant conversation history and tool results to the remote provider.

## Repository guide

| Path | Purpose |
| --- | --- |
| [`frontend/src/`](frontend/src/) | Chat interface and settings |
| [`server/`](server/) | API, execution decisions and task execution |
| [`mcp_server_db/`](mcp_server_db/), [`mcp_server_wiki/`](mcp_server_wiki/), [`mcp_server_crm/`](mcp_server_crm/) | Airline MCP tools |
| [`mock_airline/`](mock_airline/) | Synthetic airline data |
| [`training/`](training/) | Selected training procedure and offline result verification |
| [`docs/`](docs/) | Thesis PDF, diagrams and setup reference |

Model weights, frozen experiment records, runtime logs, caches and build output are excluded from Git.

## Development checks

```bash
uv run --locked --extra dev ruff check server mcp_server_db mcp_server_crm mcp_server_wiki mock_airline training
uv run --locked --extra dev ruff format --check server mcp_server_db mcp_server_crm mcp_server_wiki mock_airline training
uv run --locked --extra dev mypy
cd frontend
npm run lint
npm run typecheck
npm run build
```

Mypy covers the decision client. See [training and evaluation](training/README.md) for the research checks.
