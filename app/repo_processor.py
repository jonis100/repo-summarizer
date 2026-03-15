"""Smart file selection and context building for LLM summarization.

Strategy: priority-based truncation with a fixed character budget.
Content is added in priority order; each section is truncated to its own
limit; fetching stops when the remaining budget drops to <= 200 chars.
Stays within MAX_CONTEXT_CHARS character budget for LLM context.


Priority order:
1. Repository metadata  (always included)
2. README               (max MAX_README_CHARS)
3. Directory tree       (filtered, max MAX_TREE_CHARS)
4. Config/manifest files (max MAX_FILE_CHARS each)
5. Entry point files    (max MAX_FILE_CHARS each)

Filters out: binaries, lock files, vendor dirs, build output, IDE configs.
"""

import asyncio

import httpx

from app.github_client import GITHUB_API, RepoData, fetch_file_content

MAX_CONTEXT_CHARS = 12_000
MAX_README_CHARS = 3_000
MAX_FILE_CHARS = 1_500
MAX_TREE_CHARS = 2_000

# Directories to skip entirely
SKIP_DIRS = {
    "node_modules", "vendor", ".venv", "venv", "__pycache__", ".git",
    ".idea", ".vscode", "dist", "build", ".next", "target", ".tox",
    ".mypy_cache", ".pytest_cache", ".eggs", "egg-info", ".gradle",
    "bower_components", ".terraform", ".serverless",
}

# File extensions to skip (binary / generated)
SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".bmp",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".pyc", ".pyo", ".so", ".dll", ".dylib", ".o", ".a",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx",
    ".min.js", ".min.css", ".map",
    ".lock", ".sum",
}

# Exact filenames to skip
SKIP_FILES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "poetry.lock", "Cargo.lock", "Gemfile.lock", "composer.lock",
    "go.sum", ".DS_Store", "Thumbs.db",
}

# Config/manifest files to prioritize (high signal, small)
CONFIG_FILES = {
    "package.json", "pyproject.toml", "setup.py", "setup.cfg",
    "Cargo.toml", "go.mod", "Gemfile", "composer.json",
    "pom.xml", "build.gradle", "build.gradle.kts",
    "Makefile", "CMakeLists.txt",
    "Dockerfile", "docker-compose.yml", "docker-compose.yaml",
    ".github/workflows/ci.yml", ".github/workflows/ci.yaml",
    "tsconfig.json", "webpack.config.js", "vite.config.ts", "vite.config.js",
    "requirements.txt", "Pipfile", "tox.ini",
}

# Entry point filenames (source files that reveal project purpose)
ENTRY_POINTS = {
    "main.py", "app.py", "index.py", "cli.py", "__main__.py",
    "index.ts", "index.js", "main.ts", "main.js", "app.ts", "app.js",
    "main.go", "main.rs", "lib.rs",
    "Main.java", "App.java",
    "main.c", "main.cpp",
}


def _should_skip(path: str) -> bool:
    """Check if a file path should be excluded."""
    parts = path.split("/")

    # Skip if any component (including the last, for bare dir names) is in SKIP_DIRS
    for part in parts[:-1]:
        if part in SKIP_DIRS:
            return True
    if parts[-1] in SKIP_DIRS:
        return True

    filename = parts[-1]
    if filename in SKIP_FILES:
        return True

    for ext in SKIP_EXTENSIONS:
        if filename.endswith(ext):
            return True

    return False


def _is_config_file(path: str) -> bool:
    """Check if path is a config/manifest file."""
    filename = path.split("/")[-1]
    return path in CONFIG_FILES or filename in CONFIG_FILES


def _is_entry_point(path: str) -> bool:
    """Check if path looks like a project entry point."""
    filename = path.split("/")[-1]
    return filename in ENTRY_POINTS


def build_tree_string(tree: list[str]) -> str:
    """Build a compact directory tree representation."""
    filtered = [p for p in tree if not _should_skip(p)]
    tree_str = "\n".join(filtered)
    if len(tree_str) > MAX_TREE_CHARS:
        # Keep first N lines that fit
        lines = filtered
        result = []
        total = 0
        for line in lines:
            if total + len(line) + 1 > MAX_TREE_CHARS:
                result.append(f"... ({len(lines) - len(result)} total files)")
                break
            result.append(line)
            total += len(line) + 1
        tree_str = "\n".join(result)
    return tree_str


def select_files_to_fetch(tree: list[str]) -> list[str]:
    """Select which files to fetch content for, in priority order."""
    config_files = []
    entry_points = []

    for path in tree:
        if _should_skip(path):
            continue
        if _is_config_file(path):
            config_files.append(path)
        elif _is_entry_point(path):
            entry_points.append(path)

    # Also look for entry points in common source directories
    src_entry = []
    for path in tree:
        if _should_skip(path):
            continue
        parts = path.split("/")
        filename = parts[-1]
        # Files in src/, lib/, cmd/ directories that are entry-like
        if len(parts) >= 2 and parts[0] in ("src", "lib", "cmd", "pkg", "internal"):
            if filename in ENTRY_POINTS:
                src_entry.append(path)

    # Deduplicate, config first then entry points
    selected = []
    seen = set()
    for f in config_files + entry_points + src_entry:
        if f not in seen:
            selected.append(f)
            seen.add(f)

    return selected


async def build_llm_context(
    repo_data: RepoData,
    github_token: str | None = None,
) -> str:
    """Build the context string to send to the LLM, within the token budget."""
    sections: list[str] = []
    budget = MAX_CONTEXT_CHARS

    # 1. Repo metadata
    meta = f"Repository: {repo_data.owner}/{repo_data.repo}"
    if repo_data.description:
        meta += f"\nDescription: {repo_data.description}"
    if repo_data.language:
        meta += f"\nPrimary language: {repo_data.language}"
    if repo_data.topics:
        meta += f"\nTopics: {', '.join(repo_data.topics)}"
    if repo_data.languages:
        total_bytes = sum(repo_data.languages.values())
        lang_pcts = ", ".join(
            f"{lang} {bytes_ / total_bytes:.1%}"
            for lang, bytes_ in repo_data.languages.items()
        )
        meta += f"\nLanguages: {lang_pcts}"
    sections.append(meta)
    budget -= len(meta)

    # 2. README (truncated)
    if repo_data.readme_content:
        readme = repo_data.readme_content[:MAX_README_CHARS]
        if len(repo_data.readme_content) > MAX_README_CHARS:
            readme += "\n... (truncated)"
        section = f"\n--- README ---\n{readme}"
        sections.append(section)
        budget -= len(section)

    # 3. Directory tree
    tree_str = build_tree_string(repo_data.tree)
    if tree_str:
        section = f"\n--- FILE TREE ---\n{tree_str}"
        sections.append(section)
        budget -= len(section)

    # 4. Fetch key files in parallel, then include in priority order.
    # Cap fetches to the max number of files the budget can ever fit to avoid
    # hammering the GitHub API with requests whose results will be discarded.
    max_files = max(1, (budget - 200) // MAX_FILE_CHARS)
    files_to_fetch = select_files_to_fetch(repo_data.tree)[:max_files]
    headers = {"Accept": "application/vnd.github.v3+json"}
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"

    async with httpx.AsyncClient(
        base_url=GITHUB_API, headers=headers, timeout=15.0
    ) as client:
        contents = await asyncio.gather(*[
            fetch_file_content(repo_data.owner, repo_data.repo, path, github_token, client=client)
            for path in files_to_fetch
        ])

    for path, content in zip(files_to_fetch, contents):
        if budget <= 200:
            break
        if content is None:
            continue
        truncated = content[:min(MAX_FILE_CHARS, budget - 50)]
        if len(content) > MAX_FILE_CHARS:
            truncated += "\n... (truncated)"
        section = f"\n--- {path} ---\n{truncated}"
        sections.append(section)
        budget -= len(section)

    return "\n".join(sections)
