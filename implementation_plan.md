# Implementation Plan: GitHub Repository Summarizer API

## Context
Build a FastAPI service that accepts a GitHub repo URL, fetches key files via the GitHub REST API, and uses the Nebius Token Factory (OpenAI-compatible) LLM to generate a structured summary.

## Project Structure
```
Nabius/
├── app/
│   ├── __init__.py
│   ├── main.py              # FastAPI app, POST /summarize endpoint
│   ├── schemas.py           # Pydantic request/response models
│   ├── github_client.py     # GitHub API fetching logic
│   ├── llm_client.py        # Nebius Token Factory LLM integration
│   └── repo_processor.py    # File filtering, prioritization, context building
├── .env.example             # Template for env vars
├── .gitignore
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── implementation_plan.md   # This plan (user requested)
└── README.md
```

## Step-by-step Implementation

### 1. Project setup
- Create directory structure, `requirements.txt` (fastapi, uvicorn, httpx, openai, python-dotenv, pydantic)
- Create `.env.example` with `NEBIUS_API_KEY`, `GITHUB_TOKEN` (optional, for rate limits)
- Create `.gitignore`

### 2. Pydantic schemas (`app/schemas.py`)
- `SummarizeRequest`: `github_url: str` (validated as GitHub URL)
- `SummarizeResponse`: `summary: str`, `technologies: list[str]`, `structure: str`
- `ErrorResponse`: `status: str = "error"`, `message: str`

### 3. GitHub client (`app/github_client.py`)
- Parse owner/repo from URL (handle various GitHub URL formats)
- Use `httpx.AsyncClient` to call GitHub REST API:
  - `GET /repos/{owner}/{repo}` — repo metadata (description, language, topics)
  - `GET /repos/{owner}/{repo}/git/trees/{branch}?recursive=1` — full file tree
  - `GET /repos/{owner}/{repo}/readme` — README content (base64 decoded)
  - `GET /repos/{owner}/{repo}/contents/{path}` — fetch individual files
- Return structured data: metadata, tree, file contents

### 4. Repository processor (`app/repo_processor.py`)
**This is the core challenge — smart file selection to fit LLM context.**

Strategy (priority order):
1. **README** (always include, highest value) — cap at ~3000 chars
2. **Directory tree** (always include) — full recursive listing, compact format
3. **Config/manifest files** (high value, small size): `package.json`, `pyproject.toml`, `setup.py`, `Cargo.toml`, `go.mod`, `Gemfile`, `pom.xml`, `build.gradle`, `Makefile`, `docker-compose.yml`, `Dockerfile`, etc.
4. **Key source files** — entry points like `main.py`, `app.py`, `index.ts`, `src/lib.rs`, etc.

Filtering rules (skip these):
- Binary files (images, fonts, compiled)
- Lock files (`package-lock.json`, `poetry.lock`, `yarn.lock`, `Cargo.lock`)
- Vendor/dependency dirs (`node_modules/`, `vendor/`, `.venv/`, `__pycache__/`)
- Build output (`dist/`, `build/`, `.next/`, `target/`)
- IDE/config dirs (`.git/`, `.idea/`, `.vscode/`)
- Large generated files (`.min.js`, `.map`)

**Token budget**: ~12,000 characters total for context sent to LLM. Truncate individual files if needed. Prioritize breadth (more files summarized) over depth (full file content).

### 5. LLM client (`app/llm_client.py`)
- Use `openai` SDK with `base_url="https://api.tokenfactory.nebius.com/v1/"`
- Model: `meta-llama/Llama-3.3-70B-Instruct` (good balance of quality/speed)
- System prompt instructs LLM to return JSON with `summary`, `technologies`, `structure`
- Parse LLM response, validate against schema
- Temperature: 0.3 (factual, consistent)

### 6. FastAPI app (`app/main.py`)
- `POST /summarize` endpoint
- Error handling: 400 (bad URL), 404 (repo not found), 502 (GitHub API error), 500 (LLM error)
- Request validation via Pydantic
- Health check endpoint: `GET /health`

### 7. Docker setup
- `Dockerfile`: Python 3.12-slim, install deps, run uvicorn
- `docker-compose.yml`: service with env_file `.env`, port 8000

## Key Files to Create
| File | Purpose |
|------|---------|
| `app/main.py` | FastAPI app + routes |
| `app/schemas.py` | Request/response models |
| `app/github_client.py` | GitHub REST API integration |
| `app/repo_processor.py` | Smart file filtering & context building |
| `app/llm_client.py` | Nebius/OpenAI LLM calls |
| `requirements.txt` | Dependencies |
| `Dockerfile` | Container image |
| `docker-compose.yml` | Container orchestration |

## Verification
1. Run locally: `uvicorn app.main:app --reload`
2. Test with curl:
   ```bash
   curl -X POST http://localhost:8000/summarize \
     -H "Content-Type: application/json" \
     -d '{"github_url": "https://github.com/psf/requests"}'
   ```
3. Test error cases: invalid URL, private repo, non-existent repo
4. Test with Docker: `docker-compose up --build`
