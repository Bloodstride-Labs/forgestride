"""Forgestride: an independent GitHub REST client for Python."""
import json
import threading
import time
import math
import struct
import re
from dataclasses import dataclass
from importlib.resources import files
from typing import Any, Iterator
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from wasmtime import Instance, Module, Store

_BASE = "https://api.github.com"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _transport(url, method, headers, data, timeout):
    req = Request(url, data=data, method=method, headers=headers)
    try:
        response = build_opener(_NoRedirect).open(req, timeout=timeout)
    except HTTPError as exc:
        response = exc
    with response:
        return response.code, dict(response.headers.items()), response.read()


@dataclass(frozen=True)
class Result:
    status: int
    data: Any
    etag: str | None
    remaining: str | None
    reset: str | None
    retry_after: str | None
    request_id: str | None
    next: str | None
    link_present: bool = False
    no_store: bool = False


class GitHubError(Exception):
    def __init__(self, response: Result):
        self.response = response
        self.status = response.status
        message = response.data.get("message") if isinstance(response.data, dict) else None
        super().__init__(f"GitHub HTTP {response.status}: {message or 'Request failed'}")


def _component(value):
    if type(value) not in (int, str):
        raise TypeError("Expected text or integer")
    text = str(value)
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ValueError("Unexpected control character")
    return text


class Client:
    def __init__(self, token: str | None = None, *, timeout: float = 20,
                 version: str = "2026-03-10", transport=None):
        if timeout <= 0:
            raise ValueError("Timeout must be positive")
        self.timeout = timeout
        self._transport = transport or _transport
        self._headers = {"User-Agent": "Forgestride/0.1", "Accept": "application/vnd.github+json",
                         "X-GitHub-Api-Version": version}
        if token:
            self._headers["Authorization"] = "Bearer " + token
        self._lock = threading.Lock()
        self._snapshot = {}
        self._generation = 0
        self._store = Store()
        binary = files(__package__).joinpath("forgestride.wasm").read_bytes()
        module = Module(self._store.engine, binary)
        self._api = Instance(self._store, module, []).exports(self._store)
        if "__wasm_call_ctors" in self._api:
            self._api["__wasm_call_ctors"](self._store)

    def _call(self, name, text, *args):
        raw = text.encode("utf8")
        if len(raw) > 65536:
            raise ValueError("Input too long")
        size = 4 * len(raw) + 16
        with self._lock:
            api, store = self._api, self._store
            ptr = api["blood_alloc"](store, size, 16)
            if not ptr:
                raise MemoryError("Cannot allocate request buffer")
            try:
                mem = api["memory"]
                mem.write(store, raw, ptr)
                dst = ptr + len(raw) + 1
                length = api[name](store, ptr, len(raw), *args, dst, size-len(raw)-1)
                if length < 0:
                    raise ValueError("Invalid route or Link header")
                return bytes(mem.read(store, dst, dst+length)).decode("utf8")
            finally:
                api["blood_free"](store, ptr, size)

    def _url(self, path, query):
        if not isinstance(path, (list, tuple)) or not path:
            raise ValueError("Expected path segments")
        parts = [_component(x) for x in path]
        for key, value in (query or {}).items():
            if value is None:
                continue
            if key == "per_page" and (type(value) is not int or not 1 <= value <= 100):
                raise ValueError("per_page must be 1–100")
            parts.extend((_component(key), _component(value)))
        return _BASE + self._call("fs_route", "\n".join(parts), len(path))

    def _send(self, method, url, body=None, etag=None):
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc != "api.github.com" or parts.fragment:
            raise ValueError("Expected a GitHub API URL")
        if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("Unsupported HTTP method")
        headers = self._headers.copy()
        if etag:
            headers["If-None-Match"] = etag
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(body, allow_nan=False).encode()
        status, meta, raw = self._transport(url, method, headers, payload, self.timeout)
        h = {k.lower(): v for k, v in meta.items()}
        try:
            data = json.loads(raw) if raw else None
        except (ValueError, UnicodeError):
            data = raw.decode("utf8", errors="replace")
        ok = 200 <= status < 300 or status == 304
        link = self._call("fs_next", h["link"]) if ok and h.get("link") else None
        response = Result(status, data, h.get("etag"), h.get("x-ratelimit-remaining"),
                          h.get("x-ratelimit-reset"), h.get("retry-after"),
                          h.get("x-github-request-id"), link or None, "link" in h,
                          "no-store" in {s.strip().lower() for s in h.get("cache-control", "").split(",")})
        if not ok:
            raise GitHubError(response)
        return response

    def request(self, method: str, path, *, query=None, body=None, etag=None) -> Result:
        return self._send(method, self._url(path, query), body, etag)

    def get_with_retry(self, path, *, query=None, etag=None, max_attempts=3, max_wait_seconds=30):
        """Retry one GET with a strict cumulative sleep budget. No write operation uses this path."""
        if (type(max_attempts) is not int or not 1 <= max_attempts <= 5 or
                type(max_wait_seconds) not in (int, float) or not 0 <= max_wait_seconds <= 300):
            raise ValueError("Use 1–5 attempts and a wait budget of 0–300 seconds")
        url = self._url(path, query)
        budget = max_wait_seconds
        for attempt in range(1, max_attempts + 1):
            try:
                return self._send("GET", url, etag=etag)
            except GitHubError as error:
                r = error.response
                if attempt == max_attempts or r.status not in (403, 429, 502, 503, 504):
                    raise
                wait = 2 ** (attempt - 1)
                if r.retry_after is not None:
                    if not re.fullmatch(r"[0-9]{1,15}", r.retry_after):
                        raise
                    wait = int(r.retry_after)
                elif r.remaining != "0" and r.status in (403, 429):
                    raise
                if r.remaining == "0":
                    if not r.reset or not re.fullmatch(r"[0-9]{1,15}", r.reset):
                        raise
                    wait = max(wait, int(r.reset) - math.floor(time.time()))
                if wait > budget:
                    raise
                budget -= wait
                time.sleep(wait)

    def paginate(self, path, query=None, max_pages: int = 20) -> Iterator[dict]:
        if type(max_pages) is not int or max_pages < 1:
            raise ValueError("Expected positive max_pages")
        url = self._url(path, query)
        seen = set()
        for _ in range(max_pages):
            if not url:
                return
            if url in seen:
                raise ValueError("Pagination loop")
            seen.add(url)
            response = self._send("GET", url)
            if not isinstance(response.data, list):
                raise TypeError("Expected an array endpoint")
            yield from response.data
            url = response.next

    def repo(self, owner, repo):
        return self.request("GET", ["repos", owner, repo])

    def issue(self, owner, repo, number):
        return self.request("GET", ["repos", owner, repo, "issues", number])

    def issues(self, owner, repo, query=None, max_pages=20):
        for item in self.paginate(["repos", owner, repo, "issues"], query, max_pages):
            if "pull_request" not in item:
                yield item

    def pulls(self, owner, repo, query=None, max_pages=20):
        return self.paginate(["repos", owner, repo, "pulls"], query, max_pages)

    def _totals(self, pairs, slots):
        raw = struct.pack(f"<{len(pairs)}Q", *pairs)
        size = len(raw) + 8 * slots
        with self._lock:
            api, store = self._api, self._store
            ptr = api["blood_alloc"](store, size, 16)
            if not ptr:
                raise MemoryError("Cannot allocate contribution buffer")
            try:
                memory = api["memory"]
                if raw:
                    memory.write(store, raw, ptr)
                out = ptr + len(raw)
                if api["fs_totals"](store, ptr, len(pairs), out, slots) != 1:
                    raise ValueError("Invalid or overflowing contribution total")
                return struct.unpack(f"<{slots}Q", memory.read(store, out, out + slots * 8))
            finally:
                api["blood_free"](store, ptr, size)

    def clear_contributor_cache(self):
        with self._lock:
            self._generation += 1
            self._snapshot = {}

    def contributor_report(self, repositories, *, request_budget=20, max_pages=5, conditional=False):
        """Return bounded account totals, anonymous contributions and per-repository coverage."""
        if (not isinstance(repositories, (list, tuple)) or not 1 <= len(repositories) <= 1000
                or any(type(n) is not int or not 1 <= n <= 1000 for n in (request_budget, max_pages))):
            raise ValueError("Use 1–1000 repositories, requests and pages")
        names, targets = set(), []
        for repo in repositories:
            if (not isinstance(repo, str) or len(repo) > 256 or repo.lower() in names
                    or not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", repo)):
                raise ValueError("Expected distinct owner/repo names")
            names.add(repo.lower())
            path = ["repos", *repo.split("/"), "contributors"]
            targets.append((repo, self._url(path, {"anon": 1, "per_page": 100})))
        if type(conditional) is not bool:
            raise TypeError("Expected a boolean conditional option")
        previous, pending = {}, {}
        if conditional:
            with self._lock:
                self._generation += 1
                ticket = self._generation
                previous = self._snapshot
        requests = 0
        slots, pairs, coverage = {}, [], []
        for repo, url in targets:
            pages = 0
            seen, ids = set(), set()
            while url and requests < request_budget and pages < max_pages:
                if url in seen:
                    raise ValueError("Pagination loop")
                seen.add(url)
                cached = previous.get(url)
                response = self._send("GET", url, etag=cached[0] if cached else None)
                requests += 1
                pages += 1
                next_url, etag = response.next, response.etag
                if response.status == 304:
                    if cached is None:
                        raise ValueError("304 without cached contributor page")
                    rows = cached[1]
                    etag = etag or cached[0]
                    if not response.link_present:
                        next_url = cached[2]
                else:
                    rows = [] if response.status == 204 else response.data
                if not isinstance(rows, list) or len(rows) > 100:
                    raise ValueError("Invalid contributor page")
                for item in rows:
                    count = item.get("contributions") if isinstance(item, dict) else None
                    if type(count) is not int or not 0 <= count <= 2**53 - 1:
                        raise ValueError("Invalid contribution count")
                    account = item.get("id")
                    slot = 0
                    if account is not None:
                        if type(account) is not int or not 1 <= account <= 2**53 - 1 or account in ids:
                            raise ValueError("Invalid or repeated account ID")
                        ids.add(account)
                        slot = slots.setdefault(account, len(slots) + 1)
                    elif item.get("login") is not None:
                        raise ValueError("Missing account ID")
                    pairs.extend((slot, count))
                if conditional and etag and not response.no_store and len(etag) <= 1024:
                    safe = [{"id": item.get("id"), "contributions": item["contributions"]} for item in rows]
                    pending[url] = (etag, safe, next_url)
                url = next_url
            coverage.append({"repository": repo, "pages": pages, "truncated": bool(url)})
        totals = self._totals(pairs, len(slots) + 1)
        accounts = [{"id": key, "contributions": totals[slot]} for key, slot in slots.items()]
        accounts.sort(key=lambda row: (-row["contributions"], row["id"]))
        if conditional:
            with self._lock:
                if ticket == self._generation:
                    self._snapshot = pending
        return {"accounts": accounts, "anonymous": totals[0], "requests": requests,
                "coverage": coverage, "truncated": any(row["truncated"] for row in coverage)}

    def contributors(self, owner, repo, query=None, max_pages=20):
        return self.paginate(["repos", owner, repo, "contributors"], query, max_pages)

    @staticmethod
    def _pull_path(owner, repo, number):
        if type(number) is not int or not 1 <= number <= 2**53-1:
            raise ValueError("Invalid PR number")
        return ["repos", owner, repo, "pulls", number]

    def pull_files(self, owner, repo, number, query=None, max_pages=20):
        return self.paginate(self._pull_path(owner, repo, number) + ["files"], query, max_pages)

    def pull_reviews(self, owner, repo, number, query=None, max_pages=20):
        return self.paginate(self._pull_path(owner, repo, number) + ["reviews"], query, max_pages)

    def pull_summary(self, owner, repo, number, *, max_pages=20):
        route = self._pull_path(owner, repo, number)
        if type(max_pages) is not int or not 1 <= max_pages <= 2**53-1:
            raise ValueError("Invalid page limit")
        before = self.request("GET", route).data
        files, reviews, truncated = [], [], []
        for resource, items in (("files", files), ("reviews", reviews)):
            for page in range(1, max_pages+1):
                res = self.request("GET", route + [resource], query={"per_page": 100, "page": page})
                if not isinstance(res.data, list):
                    raise TypeError("Expected an array")
                items.extend(res.data)
                if not res.next:
                    break
                if page == max_pages:
                    truncated.append(resource)
        after = self.request("GET", route).data
        for key in ("head", "base"):
            sha = before[key]["sha"]
            if not sha or sha != after[key]["sha"]:
                raise ValueError("Pull request changed during read")
        if after.get("changed_files") != len(files) and "files" not in truncated:
            truncated.append("files")
        return dict(head=after["head"]["sha"], base=after["base"]["sha"],
                    files=files, reviews=reviews, truncated=truncated)

    def opportunities(self, repositories, *, label="good first issue", request_budget=20):
        """Page fairly across repositories and identify sources needing more requests."""
        from collections import deque
        if (not isinstance(repositories, (list, tuple)) or not 1 <= len(repositories) <= 1000
                or type(request_budget) is not int or not 1 <= request_budget <= 1000
                or not isinstance(label, str) or not label.strip() or "," in label):
            raise ValueError("Invalid repository list, label or budget")
        pending, seen = deque(), set()
        for name in repositories:
            if (not isinstance(name, str) or len(name) > 256 or name.lower() in seen
                    or not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", name)):
                raise ValueError("Expected distinct owner/repo names")
            seen.add(name.lower())
            url = self._url(["repos", *name.split("/"), "issues"],
                            {"state": "open", "labels": label, "per_page": 100})
            pending.append((name, url, set()))
        tasks, ids, requests = [], set(), 0
        while pending and requests < request_budget:
            name, url, visited = pending.popleft()
            if url in visited:
                raise ValueError("Pagination loop")
            visited.add(url)
            result = self._send("GET", url)
            requests += 1
            if not isinstance(result.data, list):
                raise TypeError("Expected issue list")
            for item in result.data:
                if "pull_request" in item or item.get("state") != "open" or item.get("assignees") != []:
                    continue
                number = item.get("number")
                if (type(number) is not int or not 1 <= number <= 2**53-1
                        or not isinstance(item.get("title"), str)):
                    raise TypeError("Malformed issue")
                if (name, number) not in ids:
                    tasks.append(dict(repository=name, number=number, title=item["title"]))
                    ids.add((name, number))
            if result.next:
                pending.append((name, result.next, visited))
        return dict(tasks=tasks, requests=requests, incomplete=[item[0] for item in pending])

    def attempt_pages(self, owner, repo, run_id, *, through, requests=10, resume=None):
        def positive(n):
            return type(n) is int and 0 < n <= 2**53-1
        if not all(map(positive, (run_id, through, requests))) or requests > 100:
            raise ValueError("Invalid run, final attempt or request budget")
        route = ["repos", owner, repo, "actions", "runs", run_id]
        scope = self._url(route, None).removeprefix("https://api.github.com")
        attempt, page, expected = 1, 1, None
        if resume is not None:
            if (not isinstance(resume, dict) or resume.get("scope") != scope or not positive(resume.get("through")) or resume.get("through") != through
                    or not positive(resume.get("attempt")) or resume["attempt"] > through
                    or not positive(resume.get("page"))):
                raise ValueError("Cursor does not belong to this run")
            attempt, page, expected = resume["attempt"], resume["page"], resume.get("expected")
        if ((page == 1 and expected is not None)
                or (page > 1 and (not positive(expected) or (page-1)*100 >= expected))):
            raise ValueError("Invalid checkpoint total")
        tracked = page == 1 or "jobIds" in resume
        prior = resume.get("jobIds", []) if resume else []
        if resume and "jobIds" in resume and (
                not isinstance(prior, list) or len(prior) != (page-1)*100 or len(prior) > 100000
                or not all(map(positive, prior)) or len(set(prior)) != len(prior)):
            raise ValueError("Invalid checkpoint jobs")
        seen = set(prior)
        for _ in range(requests):
            res = self.request("GET", route+["attempts", attempt, "jobs"], query={"page":page, "per_page":100})
            data = res.data
            if not isinstance(data, dict):
                raise ValueError("Invalid attempt")
            total, jobs = data.get("total_count"), data.get("jobs")
            if (type(total) is not int or not 0 <= total <= 2**53-1 or not isinstance(jobs, list)
                    or len(jobs)>100 or (expected is not None and total != expected)):
                raise ValueError("Invalid or changed attempt. Restart this attempt.")
            items = []
            for row in jobs:
                if (not isinstance(row, dict) or not positive(row.get("id"))
                        or not positive(row.get("run_id")) or not positive(row.get("run_attempt"))
                        or row["run_id"] != run_id or row["run_attempt"] != attempt
                        or not isinstance(row.get("name"), str) or not isinstance(row.get("status"), str)
                        or "conclusion" not in row or not isinstance(row["conclusion"], (str, type(None)))
                        or row["id"] in seen):
                    raise ValueError("Invalid or duplicate job")
                seen.add(row["id"])
                items.append({k: row[k] for k in ("id","name","status","conclusion")})
            if ((not res.next and (page-1)*100 + len(items) != total) or (res.next and (len(items) != 100 or page*100 >= total))):
                raise ValueError("Incomplete attempt. Restart this attempt.")
            cursor = None
            if res.next or attempt < through:
                cursor = dict(scope=scope, through=through, attempt=attempt if res.next else attempt+1,
                              page=page+1 if res.next else 1, expected=total if res.next else None)
            if res.next and tracked:
                if len(seen) > 100000:
                    raise ValueError("Attempt exceeds checkpoint capacity")
                cursor["jobIds"] = sorted(seen)
            yield dict(attempt=attempt, page=page, total=total, jobs=items, next=cursor.copy() if cursor else None)
            if not res.next:
                seen.clear()
                tracked = True
            if cursor is None:
                return
            attempt, page, expected = cursor["attempt"], cursor["page"], cursor["expected"]

    def workflow_jobs(self, owner, repo, run_id, *, max_pages=10, filter="latest"):
        """List GitHub Actions job outcomes, explicitly flagging partial snapshots."""
        if (type(run_id) is not int or not 1 <= run_id <= 2**53-1 or type(max_pages) is not int
                or not 1 <= max_pages <= 100 or filter not in ("latest", "all")):
            raise ValueError("Invalid run ID, page limit or filter")
        jobs, seen = [], set()
        total, pages, more, changed = None, 0, True, False
        while more and pages < max_pages:
            pages += 1
            response = self.request("GET", ["repos", owner, repo, "actions", "runs", run_id, "jobs"],
                                    query={"filter": filter, "page": pages, "per_page": 100})
            data = response.data
            if (not isinstance(data, dict) or type(data.get("total_count")) is not int
                    or not 0 <= data["total_count"] <= 2**53-1 or not isinstance(data.get("jobs"), list)
                    or len(data["jobs"]) > 100):
                raise TypeError("Malformed jobs page")
            if total is None:
                total = data["total_count"]
            changed |= total != data["total_count"]
            for row in data["jobs"]:
                if (not isinstance(row, dict) or type(row.get("id")) is not int
                        or not 1 <= row["id"] <= 2**53-1 or type(row.get("run_id")) is not int
                        or row["run_id"] != run_id or not isinstance(row.get("name"), str)
                        or not isinstance(row.get("status"), str) or "conclusion" not in row
                        or not isinstance(row["conclusion"], (str, type(None)))):
                    raise TypeError("Malformed job")
                if row["id"] in seen:
                    changed = True
                    continue
                seen.add(row["id"])
                jobs.append({k: row[k] for k in ("id", "name", "status", "conclusion")})
            more = bool(response.next)
        return dict(jobs=jobs, pages=pages, total=total,
                    incomplete=more or changed or len(jobs) != total)

    def check_summary(self, owner, repo, sha, *, max_pages=10):
        """Read the latest check runs for one immutable commit, with explicit partial results."""
        if (not isinstance(sha, str) or not re.fullmatch("[a-fA-F0-9]{40}", sha)
                or type(max_pages) is not int or not 1 <= max_pages <= 100):
            raise ValueError("Expected a full commit SHA and a page limit of 1–100")
        runs, seen = [], set()
        total, pages, more, changed = None, 0, True, False
        while more and pages < max_pages:
            pages += 1
            page = self.request("GET", ["repos", owner, repo, "commits", sha, "check-runs"],
                                query={"filter": "latest", "page": pages, "per_page": 100})
            data = page.data
            if (not isinstance(data, dict) or type(data.get("total_count")) is not int
                    or not 0 <= data["total_count"] <= 2**53-1 or not isinstance(data.get("check_runs"), list)):
                raise TypeError("Invalid check run response")
            if total is None:
                total = data["total_count"]
            changed |= total != data["total_count"]
            for item in data["check_runs"]:
                if (not isinstance(item, dict) or type(item.get("id")) is not int or not 1 <= item["id"] <= 2**53-1
                        or item.get("head_sha") != sha.lower() or not isinstance(item.get("name"), str)
                        or not isinstance(item.get("status"), str) or "conclusion" not in item
                        or not isinstance(item["conclusion"], (str, type(None)))):
                    raise TypeError("Malformed check run or wrong commit")
                if item["id"] in seen:
                    changed = True
                    continue
                seen.add(item["id"])
                runs.append({k: item[k] for k in ("id", "name", "status", "conclusion")})
            more = bool(page.next)
        if changed or more or len(runs) != total:
            state = "incomplete"
        elif not runs:
            state = "empty"
        elif any(r["status"] != "completed" for r in runs):
            state = "pending"
        elif all(r["conclusion"] == "success" for r in runs):
            state = "success"
        else:
            state = "attention"
        return dict(sha=sha.lower(), state=state, pages=pages, total=total, runs=runs)

    def release(self, owner, repo, tag=None):
        if tag is not None and (not isinstance(tag, str) or not tag.strip()):
            raise ValueError("Expected a release tag")
        suffix = ["latest"] if tag is None else ["tags", tag]
        return self.request("GET", ["repos", owner, repo, "releases", *suffix])

    def release_assets(self, owner, repo, release_id, query=None, max_pages=20):
        if type(release_id) is not int or not 1 <= release_id <= 2**53-1:
            raise ValueError("Expected a positive release ID")
        return self.paginate(["repos", owner, repo, "releases", release_id, "assets"],
                             query, max_pages)

    def releases(self, owner, repo, query=None, max_pages=20):
        return self.paginate(["repos", owner, repo, "releases"], query, max_pages)

    def commits(self, owner, repo, query=None, max_pages=20):
        return self.paginate(["repos", owner, repo, "commits"], query, max_pages)

    def create_issue(self, owner, repo, body):
        return self.request("POST", ["repos", owner, repo, "issues"], body=body)

    def comment(self, owner, repo, number, text):
        return self.request("POST", ["repos", owner, repo, "issues", number, "comments"], body={"body": text})
