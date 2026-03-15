import asyncio
import base64
import re
from dataclasses import dataclass, field

import httpx

GITHUB_API = "https://api.github.com"


@dataclass
class RepoData:
    owner: str
    repo: str
    description: str | None = None
    language: str | None = None
    topics: list[str] = field(default_factory=list)
    default_branch: str = "main"
    readme_content: str = ""
    tree: list[str] = field(default_factory=list)
    file_contents: dict[str, str] = field(default_factory=dict)
    languages: dict[str, int] = field(default_factory=dict)


def parse_github_url(url: str) -> tuple[str, str]:
    """Extract owner and repo name from a GitHub URL."""
    match = re.match(r"https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?$", url)
    if not match:
        raise ValueError(f"Cannot parse GitHub URL: {url}")
    return match.group(1), match.group(2)


async def fetch_repo_data(url: str, github_token: str | None = None) -> RepoData:
    """Fetch repository metadata, tree, README, and key files from GitHub API."""
    owner, repo = parse_github_url(url)

    headers = {"Accept": "application/vnd.github.v3+json"}
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"

    async with httpx.AsyncClient(
        base_url=GITHUB_API, headers=headers, timeout=30.0
    ) as client:
        # Fetch repo metadata
        resp = await client.get(f"/repos/{owner}/{repo}")
        if resp.status_code == 404:
            raise RepoNotFoundError(f"Repository {owner}/{repo} not found")
        if resp.status_code == 403:
            raise GitHubAPIError("GitHub API rate limit exceeded. Provide a GITHUB_TOKEN.")
        resp.raise_for_status()
        meta = resp.json()

        data = RepoData(
            owner=owner,
            repo=repo,
            description=meta.get("description"),
            language=meta.get("language"),
            topics=meta.get("topics", []),
            default_branch=meta.get("default_branch", "main"),
        )

        # Fetch file tree, README, and language breakdown in parallel
        tree_resp, readme_resp, langs_resp = await asyncio.gather(
            client.get(
                f"/repos/{owner}/{repo}/git/trees/{data.default_branch}",
                params={"recursive": "1"},
            ),
            client.get(f"/repos/{owner}/{repo}/readme"),
            client.get(f"/repos/{owner}/{repo}/languages"),
        )

        if tree_resp.status_code == 200:
            tree_data = tree_resp.json()
            data.tree = [
                item["path"]
                for item in tree_data.get("tree", [])
                if item["type"] == "blob"
            ]

        if readme_resp.status_code == 200:
            readme_data = readme_resp.json()
            content = readme_data.get("content", "")
            if content:
                data.readme_content = base64.b64decode(content).decode("utf-8", errors="replace")

        if langs_resp.status_code == 200:
            data.languages = langs_resp.json()

        return data


async def fetch_file_content(
    owner: str,
    repo: str,
    path: str,
    github_token: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> str | None:
    """Fetch a single file's content from the GitHub API.

    Accepts an optional pre-built client for connection reuse. If none is
    provided a temporary client is created for this call only.
    Raises GitHubAPIError on rate-limit / permission errors.
    Returns None if the file is missing, non-file, or oversized.
    """
    headers = {"Accept": "application/vnd.github.v3+json"}
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"

    async def _fetch(c: httpx.AsyncClient) -> str | None:
        resp = await c.get(f"/repos/{owner}/{repo}/contents/{path}")
        if resp.status_code in (403, 429):
            raise GitHubAPIError("GitHub API rate limit exceeded. Provide a GITHUB_TOKEN.")
        if resp.status_code != 200:
            return None
        file_data = resp.json()
        if file_data.get("type") != "file" or file_data.get("size", 0) > 500_000:
            return None
        content = file_data.get("content", "")
        if not content:
            return None
        return base64.b64decode(content).decode("utf-8", errors="replace")

    if client is not None:
        return await _fetch(client)
    async with httpx.AsyncClient(
        base_url=GITHUB_API, headers=headers, timeout=15.0
    ) as c:
        return await _fetch(c)


class RepoNotFoundError(Exception):
    pass


class GitHubAPIError(Exception):
    pass
