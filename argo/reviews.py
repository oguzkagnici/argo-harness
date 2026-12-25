"""Read a single public pull/merge request from its canonical forge."""
import re
from urllib.parse import quote

import httpx
from fastapi import HTTPException


def review_api(link: str) -> tuple[str, str]:
    if not isinstance(link, str) or len(link) > 500 or any(s in (".", "..") for s in link.split("/")):
        raise HTTPException(400, "Invalid review link")
    slug = r"[A-Za-z0-9_.-]+"
    match = re.fullmatch(rf"https://github\.com/({slug}/{slug})/pull/([1-9][0-9]*)/?", link)
    if match:
        return "GitHub", f"https://api.github.com/repos/{match[1]}/pulls/{match[2]}"
    match = re.fullmatch(rf"https://gitlab\.com/({slug}(?:/{slug})+)/-/merge_requests/([1-9][0-9]*)/?", link)
    if match:
        return "GitLab", f"https://gitlab.com/api/v4/projects/{quote(match[1], safe='')}/merge_requests/{match[2]}"
    raise HTTPException(400, "Expected a GitHub pull request or GitLab merge request URL")


async def review_status(link: str) -> dict:
    forge, url = review_api(link)
    try:
        async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False) as client:
            response = await client.get(url)
            response.raise_for_status()
            data = response.json()
            state = data["state"]
            head = data["head"]["sha"] if forge == "GitHub" else data["sha"]
            if not re.fullmatch("[a-f0-9]{7,64}", head):
                raise ValueError
            if data.get("merged") is True or state == "merged":
                status = "Merged"
            elif state == "closed":
                status = "Closed"
            elif state in ("open", "opened"):
                status = "Draft" if data.get("draft") else "Merge pending"
            else:
                raise ValueError
            return {"forge": forge, "state": status, "head": head, "url": link}
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        raise HTTPException(502, "Review status unavailable") from None
