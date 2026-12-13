from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
import re
import time
from typing import Any

import httpx

GITHUB_API_BASE_URL = "https://api.github.com"
DEFAULT_REQUEST_TIMEOUT_SECONDS = 10.0
DEFAULT_CONNECT_TIMEOUT_SECONDS = 5.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
PER_PAGE = 100

COMMITS_CAP = 300
PRS_CAP = 100
OPEN_PRS_CAP = 100
WORKFLOW_RUNS_CAP = 200
OPEN_PR_REVIEWS_CAP = 30

OWNER_REGEX = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")
REPO_REGEX = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


class GitHubClientError(Exception):
    """Base sanitized error for GitHub API interactions."""


class InvalidRepoIdentifierError(GitHubClientError):
    """Raised when owner or repo fails strict validation."""


class GitHubAuthError(GitHubClientError):
    """Raised when GitHub rejects the personal access token (401)."""


class GitHubPermissionError(GitHubClientError):
    """Raised when the token lacks required permissions (403)."""


class GitHubRateLimitError(GitHubClientError):
    """Raised when GitHub rate limiting is encountered (403/429)."""

    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = min(900, max(1, retry_after if retry_after is not None else 60))


class GitHubNotFoundError(GitHubClientError):
    """Raised when repository or resource is not found (404)."""


class GitHubRepoMovedError(GitHubClientError):
    """Raised when GitHub responds with a redirect (301/302/307/308)."""


class GitHubTimeoutError(GitHubClientError):
    """Raised when a GitHub request or sync time budget times out."""


def validate_owner_repo(owner: str, repo: str) -> tuple[str, str]:
    """Validate GitHub owner and repository names with conservative rules."""
    cleaned_owner = (owner or "").strip()
    cleaned_repo = (repo or "").strip()

    if not OWNER_REGEX.match(cleaned_owner):
        raise InvalidRepoIdentifierError(
            "Invalid GitHub owner name. Use 1-39 alphanumeric characters or single hyphens."
        )
    if (
        not REPO_REGEX.match(cleaned_repo)
        or cleaned_repo in (".", "..")
        or ".." in cleaned_repo
    ):
        raise InvalidRepoIdentifierError(
            "Invalid GitHub repository name."
        )
    return cleaned_owner, cleaned_repo


def parse_github_datetime(value: str | None) -> datetime | None:
    """Parse an ISO-8601 GitHub timestamp into a timezone-aware UTC datetime."""
    if not value or not isinstance(value, str):
        return None
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_retry_after(headers: httpx.Headers) -> int | None:
    raw = headers.get("Retry-After")
    if raw is not None:
        try:
            return max(0, int(raw))
        except ValueError:
            return None
    reset_raw = headers.get("X-RateLimit-Reset")
    if reset_raw is not None:
        try:
            reset_ts = int(reset_raw)
            return max(0, reset_ts - int(time.time()))
        except ValueError:
            return None
    return None


def _object_list(value, fields):
    """Validate the types of consumed provider fields; optional fields may be null."""
    def matches(item, schema):
        if not isinstance(item, dict):
            return False
        for name, expected in schema.items():
            field = item.get(name)
            if field is None:
                continue
            if isinstance(expected, dict):
                if not matches(field, expected):
                    return False
            elif type(field) is not expected:
                return False
        return True

    return isinstance(value, list) and all(matches(item, fields) for item in value)


_USER = {"login": str}
_COMMIT = {"sha": str, "author": _USER, "commit": {
    "author": {"name": str, "date": str}, "committer": {"date": str}, "message": str,
}}
_PR = {"number": int, "user": _USER, "head": {"ref": str, "sha": str},
       "state": str, "title": str, "created_at": str, "updated_at": str,
       "closed_at": str, "merged_at": str}
_REVIEW = {"user": _USER, "state": str, "submitted_at": str}
_RUN = {"id": int, "name": str, "status": str, "conclusion": str,
        "run_started_at": str, "created_at": str, "updated_at": str,
        "head_sha": str, "head_branch": str}


class GitHubClient:
    """Bounded, redirect-disabled HTTPX client for api.github.com."""

    def __init__(
        self,
        token: str,
        *,
        timeout_seconds: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._token = (token or "").strip()
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    def _build_client(self, request_timeout: float) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {
            "base_url": GITHUB_API_BASE_URL,
            "follow_redirects": False,
            "timeout": httpx.Timeout(
                request_timeout,
                connect=min(DEFAULT_CONNECT_TIMEOUT_SECONDS, request_timeout),
            ),
            "headers": {
                "Accept-Encoding": "identity",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "Authorization": f"Bearer {self._token}",
                "User-Agent": "ProjectOS-GitHub-Sync",
            },
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    def _effective_timeout(self, deadline_monotonic: float | None) -> float:
        if deadline_monotonic is None:
            return self._timeout_seconds
        remaining = deadline_monotonic - time.monotonic()
        if remaining <= 0:
            raise GitHubTimeoutError("GitHub sync exceeded total time budget.")
        return min(self._timeout_seconds, remaining)

    def _request_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        resource_label: str,
        required_permission: str,
        deadline_monotonic: float | None = None,
    ) -> Any:
        timeout = self._effective_timeout(deadline_monotonic)
        async def read_body():
            async with asyncio.timeout(timeout), self._build_client(timeout) as client:
                async with client.stream("GET", path, params=params) as response:
                    self._check_status(response, resource_label, required_permission)
                    # Identity encoding makes the wire and decoded bounds identical.
                    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                        raise GitHubClientError("Unexpected GitHub response encoding.")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                            raise GitHubClientError("GitHub response exceeded the size limit.")
                        body.extend(chunk)
                    return body

        try:
            body = asyncio.run(read_body())
        except (TimeoutError, httpx.TimeoutException):
            raise GitHubTimeoutError(
                f"GitHub API request timed out while fetching {resource_label}."
            ) from None
        except httpx.HTTPError:
            raise GitHubClientError(
                f"Network error while fetching {resource_label} from GitHub."
            ) from None

        try:
            return json.loads(body)
        except (ValueError, RecursionError):
            raise GitHubClientError(
                f"Invalid JSON response from GitHub while fetching {resource_label}."
            ) from None

    @staticmethod
    def _check_status(response, resource_label, required_permission):
        status_code = response.status_code
        if status_code in (301, 302, 307, 308):
            raise GitHubRepoMovedError("Repository moved or renamed.")
        if status_code == 401:
            raise GitHubAuthError("GitHub token is invalid or expired.")
        if status_code in (403, 429):
            rate_remaining = response.headers.get("X-RateLimit-Remaining")
            if status_code == 429 or rate_remaining == "0" or "Retry-After" in response.headers:
                retry_after = _parse_retry_after(response.headers)
                raise GitHubRateLimitError(
                    "GitHub API rate limit exceeded. Please try again later.",
                    retry_after=retry_after,
                )
            raise GitHubPermissionError(
                f"Token cannot read {resource_label}: grant {required_permission} read access."
            )
        if status_code == 404:
            raise GitHubNotFoundError(
                f"Repository or {resource_label} not found, or token lacks access."
            )
        if status_code >= 400:
            raise GitHubClientError(
                f"GitHub API returned HTTP {status_code} while fetching {resource_label}."
            )

    def validate_repo(self, owner: str, repo: str) -> dict[str, Any]:
        owner, repo = validate_owner_repo(owner, repo)
        data = self._request_json(
            f"/repos/{owner}/{repo}",
            resource_label="repository",
            required_permission="Contents or Metadata",
        )
        if not isinstance(data, dict):
            raise GitHubClientError("Unexpected response format from GitHub repository check.")
        return data

    def fetch_commits(
        self,
        owner: str,
        repo: str,
        since: datetime,
        *,
        deadline_monotonic: float | None = None,
    ) -> list[dict[str, Any]]:
        owner, repo = validate_owner_repo(owner, repo)
        since_iso = since.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        results: list[dict[str, Any]] = []
        max_pages = (COMMITS_CAP + PER_PAGE - 1) // PER_PAGE

        for page in range(1, max_pages + 1):
            payload = self._request_json(
                f"/repos/{owner}/{repo}/commits",
                params={"since": since_iso, "per_page": PER_PAGE, "page": page},
                resource_label="commits",
                required_permission="Contents",
                deadline_monotonic=deadline_monotonic,
            )
            if not _object_list(payload, _COMMIT):
                raise GitHubClientError("Unexpected response format while fetching commits.")
            if not payload:
                break
            remaining_cap = COMMITS_CAP - len(results)
            results.extend(payload[:remaining_cap])
            if len(results) >= COMMITS_CAP or len(payload) < PER_PAGE:
                break
        return results

    def fetch_pull_requests(
        self,
        owner: str,
        repo: str,
        since: datetime,
        *,
        deadline_monotonic: float | None = None,
    ) -> list[dict[str, Any]]:
        owner, repo = validate_owner_repo(owner, repo)
        since_utc = since.astimezone(timezone.utc)
        by_number: dict[int, dict[str, Any]] = {}

        # 1. Fetch recently updated PRs (last 90 days, capped at PRS_CAP)
        recent_count = 0
        max_pages = 5  # safety upper bound in case of dense pages
        for page in range(1, max_pages + 1):
            payload = self._request_json(
                f"/repos/{owner}/{repo}/pulls",
                params={
                    "state": "all",
                    "sort": "updated",
                    "direction": "desc",
                    "per_page": PER_PAGE,
                    "page": page,
                },
                resource_label="pull requests",
                required_permission="Pull requests",
                deadline_monotonic=deadline_monotonic,
            )
            if not _object_list(payload, _PR):
                raise GitHubClientError("Unexpected response format while fetching pull requests.")
            if not payload:
                break

            reached_cutoff = False
            for item in payload:
                updated_at = parse_github_datetime(item.get("updated_at"))
                if updated_at is not None and updated_at < since_utc:
                    reached_cutoff = True
                    break
                number = item.get("number")
                if isinstance(number, int):
                    by_number[number] = item
                    recent_count += 1
                if recent_count >= PRS_CAP:
                    break

            if reached_cutoff or recent_count >= PRS_CAP or len(payload) < PER_PAGE:
                break

        # 2. Fetch open PRs with no time window (oldest created first, cap 100)
        open_payload = self._request_json(
            f"/repos/{owner}/{repo}/pulls",
            params={
                "state": "open",
                "sort": "created",
                "direction": "asc",
                "per_page": PER_PAGE,
                "page": 1,
            },
            resource_label="open pull requests",
            required_permission="Pull requests",
            deadline_monotonic=deadline_monotonic,
        )
        if not _object_list(open_payload, _PR):
            raise GitHubClientError("Unexpected response format while fetching open pull requests.")
        for item in open_payload[:OPEN_PRS_CAP]:
            number = item.get("number")
            if isinstance(number, int) and number not in by_number:
                by_number[number] = item

        return list(by_number.values())

    def fetch_pr_reviews(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        deadline_monotonic: float | None = None,
    ) -> list[dict[str, Any]]:
        owner, repo = validate_owner_repo(owner, repo)
        payload = self._request_json(
            f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
            params={"per_page": PER_PAGE, "page": 1},
            resource_label="pull request reviews",
            required_permission="Pull requests",
            deadline_monotonic=deadline_monotonic,
        )
        if not _object_list(payload, _REVIEW):
            raise GitHubClientError("Unexpected response format while fetching pull request reviews.")
        return payload[:PER_PAGE]

    def fetch_workflow_runs(
        self,
        owner: str,
        repo: str,
        since: datetime,
        *,
        deadline_monotonic: float | None = None,
    ) -> list[dict[str, Any]]:
        owner, repo = validate_owner_repo(owner, repo)
        since_date = since.astimezone(timezone.utc).date().isoformat()
        results: list[dict[str, Any]] = []
        max_pages = (WORKFLOW_RUNS_CAP + PER_PAGE - 1) // PER_PAGE

        for page in range(1, max_pages + 1):
            payload = self._request_json(
                f"/repos/{owner}/{repo}/actions/runs",
                params={"created": f">={since_date}", "per_page": PER_PAGE, "page": page},
                resource_label="workflow runs",
                required_permission="Actions",
                deadline_monotonic=deadline_monotonic,
            )
            if not isinstance(payload, dict) or not _object_list(payload.get("workflow_runs"), _RUN):
                raise GitHubClientError("Unexpected response format while fetching workflow runs.")
            runs = payload["workflow_runs"]
            if not runs:
                break
            remaining_cap = WORKFLOW_RUNS_CAP - len(results)
            results.extend(runs[:remaining_cap])
            if len(results) >= WORKFLOW_RUNS_CAP or len(runs) < PER_PAGE:
                break
        return results
