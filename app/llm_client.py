import json
import logging

from openai import AsyncOpenAI

logger = logging.getLogger(__name__)

NEBIUS_BASE_URL = "https://api.tokenfactory.nebius.com/v1/"
MODEL = "meta-llama/Llama-3.3-70B-Instruct"

SYSTEM_PROMPT = """You are a technical analyst. Given information about a GitHub repository (metadata, README, file tree, and key file contents), produce a JSON object with exactly these fields:

{
  "summary": "Requests is a simple, elegant Python HTTP library that lets you send HTTP/1.1 requests easily. It abstracts the complexity of making requests behind a simple API, supporting features like sessions, authentication, and automatic JSON decoding.",
  "technologies": ["Python", "urllib3", "certifi", "charset-normalizer", "idna"],
  "structure": "The library source lives in src/requests/, with tests in tests/ and documentation in docs/. A standard Python package layout with pyproject.toml for build configuration."
}

Rules:
- summary: Describe the project's purpose and main features. Be specific, not generic.
- technologies: Include programming languages, frameworks, key libraries, and tools. Be specific (e.g., "FastAPI" not just "Python web framework").
- structure: Describe the directory layout and organization pattern.
- Return ONLY valid JSON, no markdown fences, no extra text."""


async def generate_summary(
    context: str, api_key: str
) -> dict[str, str | list[str]]:
    """Send repository context to the LLM and parse the structured response."""
    client = AsyncOpenAI(base_url=NEBIUS_BASE_URL, api_key=api_key)

    response = await client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Analyze this repository:\n\n{context}"},
        ],
        temperature=0.3,
        max_tokens=1024,
    )

    raw = response.choices[0].message.content.strip()

    # Strip markdown code fences if the model wraps its output
    if raw.startswith("```"):
        lines = raw.split("\n")
        # Remove first and last lines (```json and ```)
        lines = [l for l in lines if not l.strip().startswith("```")]
        raw = "\n".join(lines)

    try:
        result = json.loads(raw)
    except json.JSONDecodeError as e:
        logger.error("LLM returned invalid JSON: %s", raw[:500])
        raise LLMResponseError(f"Failed to parse LLM response as JSON: {e}") from e

    # Validate expected fields
    if not isinstance(result.get("summary"), str):
        raise LLMResponseError("LLM response missing 'summary' field")
    if not isinstance(result.get("technologies"), list):
        raise LLMResponseError("LLM response missing 'technologies' field")
    if not isinstance(result.get("structure"), str):
        raise LLMResponseError("LLM response missing 'structure' field")

    return result


class LLMResponseError(Exception):
    pass
