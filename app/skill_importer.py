from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote, urlparse

import httpx

from .database import parse_skill_markdown
from .i18n import tr

GITHUB_BLOB_RE = re.compile(r"^/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$")
GITHUB_TREE_RE = re.compile(r"^/([^/]+)/([^/]+)/tree/([^/]+)(?:/(.*))?$")
GITHUB_REPO_RE = re.compile(r"^/([^/]+)/([^/]+)/?$")


def parse_github_url(url: str) -> dict[str, str]:
    """Classifies a URL into:
    - {'kind': 'raw', 'url': ..., 'name': ...}
    - {'kind': 'gh_tree', 'owner': ..., 'repo': ..., 'ref': ..., 'path': ...}
    - {'kind': 'gh_repo', 'owner': ..., 'repo': ...}
    """
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError(tr("The link must start with http:// or https://"))

    host = parsed.netloc.lower()
    path = unquote(parsed.path)

    if host in ("github.com", "www.github.com"):
        m_blob = GITHUB_BLOB_RE.match(path)
        if m_blob:
            owner, repo, ref, file_path = m_blob.groups()
            raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{file_path}"
            parts = [p for p in file_path.split("/") if p]
            fname = parts[-2] if len(parts) >= 2 and parts[-1].upper() == "SKILL.MD" else parts[-1].rsplit(".", 1)[0]
            return {"kind": "raw", "url": raw_url, "name": fname}

        m_tree = GITHUB_TREE_RE.match(path)
        if m_tree:
            owner, repo, ref, sub_path = m_tree.groups()
            return {
                "kind": "gh_tree",
                "owner": owner,
                "repo": repo,
                "ref": ref,
                "path": (sub_path or "").strip("/"),
            }

        m_repo = GITHUB_REPO_RE.match(path)
        if m_repo:
            owner, repo = m_repo.groups()
            if repo.endswith(".git"):
                repo = repo[:-4]
            return {"kind": "gh_repo", "owner": owner, "repo": repo}

    # Direct raw.githubusercontent.com / gist / arbitrary markdown URL
    parts = [p for p in path.split("/") if p]
    fallback = "Imported skill"
    if parts:
        if len(parts) >= 2 and parts[-1].upper() == "SKILL.MD":
            fallback = parts[-2]
        else:
            fallback = parts[-1].rsplit(".", 1)[0] or fallback
    return {"kind": "raw", "url": url.strip(), "name": fallback}


async def fetch_skills_from_url(url: str, max_skills: int = 30) -> list[dict[str, str]]:
    info = parse_github_url(url)
    headers = {
        "User-Agent": "AI-Command-Center-Windows/1.0",
        "Accept": "application/vnd.github+json",
    }

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        if info["kind"] == "raw":
            resp = await client.get(info["url"], headers={"User-Agent": headers["User-Agent"]})
            resp.raise_for_status()
            return [parse_skill_markdown(resp.text, fallback_name=info["name"])]

        owner = info["owner"]
        repo = info["repo"]
        sub_path = info.get("path", "")

        if info["kind"] == "gh_repo":
            repo_resp = await client.get(f"https://api.github.com/repos/{owner}/{repo}", headers=headers)
            repo_resp.raise_for_status()
            ref = repo_resp.json().get("default_branch") or "main"
        else:
            ref = info["ref"]

        # Note: if branch name contains slashes, tree API still works when ref is valid branch/SHA;
        # fallback to /contents API if /git/trees returns 404.
        tree_resp = await client.get(
            f"https://api.github.com/repos/{owner}/{repo}/git/trees/{ref}?recursive=1",
            headers=headers,
        )

        candidate_files: list[str] = []
        if tree_resp.status_code == 200:
            tree_items: list[dict[str, Any]] = tree_resp.json().get("tree") or []
            prefix = f"{sub_path}/" if sub_path else ""
            blobs = [
                item["path"]
                for item in tree_items
                if item.get("type") == "blob"
                and (not sub_path or item["path"] == sub_path or item["path"].startswith(prefix))
            ]
            # Prefer SKILL.md files first
            skill_mds = [p for p in blobs if p.split("/")[-1].upper() == "SKILL.MD"]
            if skill_mds:
                candidate_files = skill_mds[:max_skills]
            else:
                # Fallback: markdown files in that folder (excluding changelogs/licenses)
                other_mds = [
                    p
                    for p in blobs
                    if p.lower().endswith(".md")
                    and p.split("/")[-1].lower() not in ("license.md", "changelog.md", "contributing.md")
                ]
                candidate_files = other_mds[:max_skills]
        else:
            # Fallback to Contents API (e.g., if branch ref has '/')
            contents_url = f"https://api.github.com/repos/{owner}/{repo}/contents/{sub_path}"
            c_resp = await client.get(contents_url, params={"ref": ref}, headers=headers)
            c_resp.raise_for_status()
            c_data = c_resp.json()
            if isinstance(c_data, dict) and c_data.get("type") == "file":
                dl = c_data.get("download_url")
                if dl:
                    r = await client.get(dl)
                    r.raise_for_status()
                    return [parse_skill_markdown(r.text, fallback_name=sub_path.split("/")[-1])]
            elif isinstance(c_data, list):
                for entry in c_data:
                    if entry.get("type") == "file" and str(entry.get("name", "")).upper() == "SKILL.MD":
                        candidate_files.append(entry["path"])

        if not candidate_files:
            raise ValueError(tr("No SKILL.md (or .md) files were found in that GitHub repository or folder."))

        results: list[dict[str, str]] = []
        for fpath in candidate_files:
            raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{fpath}"
            r = await client.get(raw_url, headers={"User-Agent": headers["User-Agent"]})
            if r.status_code != 200 or not r.text.strip():
                continue
            parts = [p for p in fpath.split("/") if p]
            if len(parts) >= 2 and parts[-1].upper() == "SKILL.MD":
                fb_name = parts[-2]
            elif parts[-1].upper() in ("SKILL.MD", "README.MD"):
                fb_name = repo
            else:
                fb_name = parts[-1].rsplit(".", 1)[0]
            parsed_skill = parse_skill_markdown(r.text, fallback_name=fb_name)
            if parsed_skill["category"] == "Imported":
                parsed_skill["category"] = f"GitHub · {repo}"
            results.append(parsed_skill)

        if not results:
            raise ValueError(tr("Could not download the skill contents from GitHub."))
        return results
