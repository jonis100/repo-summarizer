"""
Integration test: runs POST /summarize against a set of real GitHub repos
and prints a formatted report with results and latency.

Usage:
    python test_repos.py [--base-url http://localhost:8000]
"""

import asyncio
import sys
import argparse
import textwrap
from dataclasses import dataclass

import httpx

TEST_REPOS = [
    ("psf/requests",       "https://github.com/psf/requests",       "Python HTTP library"),
    ("expressjs/express",  "https://github.com/expressjs/express",  "Node.js web framework"),
    ("vuejs/vue",          "https://github.com/vuejs/vue",          "JavaScript UI framework"),
    ("cli/cli",            "https://github.com/cli/cli",            "Go — GitHub CLI"),
    ("rails/rails",        "https://github.com/rails/rails",        "Ruby web framework"),
    ( "openclaw/openclaw",   "https://github.com/openclaw/openclaw",   "OpenClaw — Personal AI Assistant"),
    ( "doesntexist123/doesntexist",   "https://github.com/doesntexist123/doesntexist",   "Doesn't exist (should trigger 404)"),
    ("anomalyco/opencode",    "https://github.com/anomalyco/opencode",    "openCode — Open Source Community"),
]

TIMEOUT = 120  # seconds — LLM calls can be slow


@dataclass
class Result:
    repo: str
    label: str
    ok: bool
    latency_ms: float
    summary: str = ""
    technologies: list[str] = None
    structure: str = ""
    error_code: str = ""
    error_message: str = ""

    def __post_init__(self):
        if self.technologies is None:
            self.technologies = []


async def test_repo(client: httpx.AsyncClient, slug: str, url: str, label: str) -> Result:
    try:
        t0 = asyncio.get_event_loop().time()
        resp = await client.post("/summarize", json={"github_url": url}, timeout=TIMEOUT)
        latency_ms = round((asyncio.get_event_loop().time() - t0) * 1000, 1)
        data = resp.json()

        if resp.status_code == 200:
            return Result(
                repo=slug,
                label=label,
                ok=True,
                latency_ms=latency_ms,
                summary=data["summary"],
                technologies=data["technologies"],
                structure=data["structure"],
            )
        else:
            detail = data.get("detail", {})
            msg = (
                detail.get("message")
                or data.get("message")
                or str(data)
            )
            return Result(
                repo=slug,
                label=label,
                ok=False,
                latency_ms=latency_ms,
                error_code=f"HTTP {resp.status_code}",
                error_message=msg,
            )
    except Exception as e:
        return Result(repo=slug, label=label, ok=False, latency_ms=0, error_message=str(e))


def print_result(r: Result, index: int, total: int) -> None:
    status = "✓" if r.ok else "✗"
    print(f"\n{'─' * 72}")
    print(f"[{index}/{total}] {status}  {r.repo}  ({r.label})")
    print(f"{'─' * 72}")

    if not r.ok:
        print(f"  ERROR: {r.error_code}  {r.error_message}")
        return

    print(f"  Latency : {r.latency_ms:,.0f} ms")
    print()

    summary_lines = textwrap.wrap(r.summary, width=68, initial_indent="  ", subsequent_indent="  ")
    print("  SUMMARY")
    print("\n".join(summary_lines))

    print()
    print("  TECHNOLOGIES")
    print(f"  {', '.join(r.technologies)}")

    print()
    structure_lines = textwrap.wrap(r.structure, width=68, initial_indent="  ", subsequent_indent="  ")
    print("  STRUCTURE")
    print("\n".join(structure_lines))


def print_summary_table(results: list[Result]) -> None:
    print(f"\n{'═' * 100}")
    print("  SUMMARY TABLE")
    print(f"{'═' * 100}")
    print(f"  {'Repo':<28} {'Status':<8} {'Latency':>12}   {'Code':<12} {'Error Message'}")
    print(f"  {'─' * 28} {'─' * 8} {'─' * 12}   {'─' * 12} {'─' * 35}")
    total_latency = 0
    passed = 0
    for r in results:
        status = "OK" if r.ok else "FAIL"
        latency = f"{r.latency_ms:,.0f} ms" if r.latency_ms else "—"
        code = r.error_code if not r.ok else ""
        message = r.error_message if not r.ok else ""
        print(f"  {r.repo:<28} {status:<8} {latency:>12}   {code:<12} {message}")
        if r.ok:
            total_latency += r.latency_ms
            passed += 1
    print(f"  {'─' * 28} {'─' * 8} {'─' * 12}   {'─' * 12} {'─' * 35}")
    avg = f"{total_latency / passed:,.0f} ms" if passed else "—"
    print(f"  {'Average latency':<28} {'':8} {avg:>12}")
    print(f"  {'Passed':<28} {passed}/{len(results)}")
    print(f"{'═' * 100}\n")


async def run(base_url: str) -> None:
    print(f"Testing {len(TEST_REPOS)} repos against {base_url}")
    print("Requests run sequentially to avoid GitHub rate limiting.\n")

    async with httpx.AsyncClient(base_url=base_url) as client:
        # Health check
        try:
            health = await client.get("/health", timeout=5)
            health.raise_for_status()
        except Exception as e:
            print(f"ERROR: Server not reachable at {base_url} — {e}")
            sys.exit(1)

        results: list[Result] = []
        total = len(TEST_REPOS)

        for i, (slug, url, label) in enumerate(TEST_REPOS, start=1):
            print(f"[{i}/{total}] Fetching {slug} ...", end="", flush=True)
            r = await test_repo(client, slug, url, label)
            print(f" done ({r.latency_ms:,.0f} ms)" if r.ok else " FAILED")
            results.append(r)
            # Small delay between requests to be polite to GitHub API
            if i < total:
                await asyncio.sleep(5)

        for i, r in enumerate(results, start=1):
            print_result(r, i, total)

        print_summary_table(results)


def main() -> None:
    parser = argparse.ArgumentParser(description="Test the summarizer API against real repos")
    parser.add_argument(
        "--base-url",
        default="http://localhost:8000",
        help="Base URL of the running API (default: http://localhost:8000)",
    )
    args = parser.parse_args()
    asyncio.run(run(args.base_url))


if __name__ == "__main__":
    main()
