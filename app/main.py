import os
import time
import logging

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.schemas import SummarizeRequest, SummarizeResponse, ErrorResponse
from app.github_client import fetch_repo_data, RepoNotFoundError, GitHubAPIError
from app.repo_processor import build_llm_context
from app.llm_client import generate_summary, LLMResponseError

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="GitHub Repository Summarizer",
    description="Analyzes a public GitHub repository and returns a structured summary.",
    version="1.0.0",
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=400,
        content={"status": "error", "message": "Invalid GitHub repository URL"},
    )


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post(
    "/summarize",
    response_model=SummarizeResponse,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
    },
)
async def summarize(request: SummarizeRequest):
    start = time.perf_counter()
    nebius_key = os.getenv("NEBIUS_API_KEY")
    if not nebius_key:
        raise HTTPException(status_code=500, detail={"status": "error", "message": "NEBIUS_API_KEY not configured"})

    github_token = os.getenv("GITHUB_TOKEN")

    # 1. Fetch repo data from GitHub
    try:
        repo_data = await fetch_repo_data(request.github_url, github_token)
    except RepoNotFoundError as e:
        raise HTTPException(status_code=404, detail={"status": "error", "message": str(e)})
    except GitHubAPIError as e:
        raise HTTPException(status_code=502, detail={"status": "error", "message": str(e)})
    except Exception as e:
        logger.exception("Failed to fetch repository data")
        raise HTTPException(status_code=502, detail={"status": "error", "message": f"GitHub API error: {e}"})

    # 2. Build LLM context (smart file selection)
    try:
        context = await build_llm_context(repo_data, github_token)
    except Exception as e:
        logger.exception("Failed to process repository contents")
        raise HTTPException(status_code=500, detail={"status": "error", "message": f"Failed to process repository: {e}"})

    # 3. Generate summary via LLM
    try:
        result = await generate_summary(context, nebius_key)
    except LLMResponseError as e:
        raise HTTPException(status_code=500, detail={"status": "error", "message": f"LLM error: {e}"})
    except Exception as e:
        logger.exception("LLM request failed")
        raise HTTPException(status_code=500, detail={"status": "error", "message": f"LLM service error: {e}"})

    latency_ms = round((time.perf_counter() - start) * 1000, 1)
    logger.info("[summarize] %s — %s ms", request.github_url, f"{latency_ms:,.0f}")
    return SummarizeResponse(
        summary=result["summary"],
        technologies=result["technologies"],
        structure=result["structure"],
    )
