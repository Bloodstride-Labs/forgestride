# Forgestride

An independent client for the public GitHub REST API with Python, JavaScript and TypeScript bindings. A small Blood module handles UTF-8 path and query encoding and extracts the next URL from GitHub pagination headers. Python uses urllib and Wasmtime. Node and browsers use fetch and WebAssembly.

[Interactive public issue browser](https://bloodstride-labs.vercel.app/forgestride) · [Contributing](CONTRIBUTING.md) · [Blood source](native/lib.blood)

**Try it offline** · [List unclaimed issues offline](examples/first-run.mjs) · [Find an open starter task](https://github.com/Bloodstride-Labs/forgestride/issues?q=is%3Aissue+is%3Aopen+no%3Aassignee+-linked%3Apr+label%3A%22good+first+issue%22)

A simulated GitHub response includes a pull request and an assigned issue. Only the free task survives. From this checkout with Node.js 22+, run `node examples/first-run.mjs`. Expect `Available issue 17`.

**[Open the workbench · Compare GitHub contributors](https://forgestride.vercel.app/workbench/)**

Combine account totals across public repositories and see exactly which repositories your request budget covered. The initial preview uses simulated data. Run explicitly to query GitHub without credentials. Use one public owner/repository per line, up to ten.

For a local preview, run `python -m http.server 8000 --bind 127.0.0.1 --directory web` from this checkout and open [the local workbench](http://127.0.0.1:8000/workbench/). Run `node tests/workbench.mjs` to exercise the sample and error cases.

## Install from source

This is an early alternative for common Octokit and PyGithub workflows. It has its own API. It does not implement GraphQL, GitHub Enterprise origins, OAuth login flows, automatic retries, file uploads, or the full endpoint surface of those clients.

```sh
git clone https://github.com/Bloodstride-Labs/forgestride.git
cd forgestride
python -m pip install .
npm pack
```

Python 3.10+ needs Wasmtime, installed by pip. Use a virtual environment. The resulting npm tarball contains the ES module, TypeScript declarations and the same compiled Blood module. In another project, run `npm install /absolute/path/to/bloodstride-labs-forgestride-0.1.0.tgz`. Use Node 22+. No package registry publication is required.

## JavaScript and TypeScript

```js
import { createClient } from '@bloodstride-labs/forgestride'
const client = await createClient()
const result = await client.repo('Bloodstride-Labs', 'bloodframe')
console.log(result.data.full_name, result.remaining)
for await (const issue of client.issues('Bloodstride-Labs', 'bloodframe',
    {state:'open', labels:'good first issue', per_page:10}, 2)) {
  console.log(issue.number, issue.title)
}
```

In a browser, serve `web/` over HTTP and import `createClient` from `./forgestride.mjs`. The default module URL is relative to the adapter. A bundler can instead pass the module bytes as the `source` option. Only use public access in a browser demo.

## Python

```python
from forgestride import Client
client = Client()
result = client.repo("Bloodstride-Labs", "bloodframe")
print(result.data["full_name"], result.remaining)
for issue in client.issues("Bloodstride-Labs", "bloodframe",
                           {"state": "open", "labels": "good first issue", "per_page": 10},
                           max_pages=2):
    print(issue["number"], issue["title"])
```

## Review the open pull request queue

Use `pulls` to exclude ordinary issues. These examples request only the first
page of up to 5 open pull requests, even when GitHub provides a next link.

```python
from forgestride import Client

client = Client()
pulls = list(client.pulls("Bloodstride-Labs", "bloodframe",
                          {"state": "open", "per_page": 5}, max_pages=1))
if not pulls:
    print("No open pull requests")
for pr in pulls:
    print(f"#{pr['number']} {pr['title']}")
```

```js
import { createClient } from '@bloodstride-labs/forgestride'

const client = await createClient()
let found = false
for await (const pr of client.pulls('Bloodstride-Labs', 'bloodframe',
    {state: 'open', per_page: 5}, 1)) {
  found = true
  console.log('#' + pr.number, pr.title)
}
if (!found) console.log('No open pull requests')
```

## Build a contributor report

These calls use the clients initialized above. Set a page budget to bound requests. With anonymous entries enabled, a login may be absent. Count contributions without printing email addresses.

~~~python
for person in client.contributors("Bloodstride-Labs", "bloodframe", {"anon": 1}, max_pages=2):
    print(person.get("login") or "Anonymous", person["contributions"])
~~~

~~~ts
for await (const person of client.contributors("Bloodstride-Labs", "bloodframe", {anon: 1}, 2)) {
  const count: number = person.contributions
  console.log(person.login ?? "Anonymous", count)
}
~~~

## Compare contributors across repositories

From a current checkout, use a global request budget and a per-repository page cap. Repositories are read in input order. Both limits default to 20 requests and 5 pages per repository respectively. Supply 1–1,000 distinct owner/repo names and positive limits up to 1,000. The method requests up to 100 entries per page.

~~~js
const report = await client.contributorReport(
  ['Bloodstride-Labs/mathstride', 'Bloodstride-Labs/bloodframe'],
  {requestBudget: 6, maxPages: 4}
)
console.log(report.accounts, report.anonymous, report.coverage)
~~~

~~~python
report = client.contributor_report(
    ["Bloodstride-Labs/mathstride", "Bloodstride-Labs/bloodframe"],
    request_budget=6, max_pages=4,
)
print(report["accounts"], report["anonymous"], report["coverage"])
~~~

Accounts are grouped by stable numeric ID, even after a login change. Results sort by decreasing contributions and then increasing ID. Anonymous contributions are a separate total, with no names or email addresses. Coverage reports pages per repository and a truncated flag. A skipped repository has zero pages and is truncated. Check the top-level truncated flag before comparing totals. This describes the pages returned by GitHub, not a point-in-time snapshot.

HTTP errors, malformed records, repeated IDs within a repository, pagination loops and unsafe integer totals raise an error. No automatic retries occur. The Blood fs_totals export consumes pairs of dense slot and count as uint64 values. Slot zero is anonymous. Use a separate output array and discard it on failure.

## Refresh a dashboard with conditional requests

Enable conditional reads on the same client for both the initial report and later refreshes. The default is off.

~~~js
const refresh = () => client.contributorReport(['org/a', 'org/b'], {conditional: true})
const initial = await refresh()
const updated = await refresh()
client.clearContributorCache()
~~~

~~~python
initial = client.contributor_report(["org/a", "org/b"], conditional=True)
updated = client.contributor_report(["org/a", "org/b"], conditional=True)
client.clear_contributor_cache()
~~~

Each page is still requested and counts toward the budget. A matching ETag allows a 304 response to reuse the validated numeric records and pagination link. Pages without validators or marked no-store are skipped by the cache. The latest successful refresh replaces the in-memory snapshot, so a smaller report drops unused pages. A failed request raises an exception and never silently serves an older report.

The cache belongs to one client and one credential context. Do not share a client between accounts. Use the clear method when ending a session. Up to 1,000 pages with 100 entries each are retained. A concurrent older refresh cannot overwrite a newer snapshot or undo a clear.

## Retry a conditional read without replaying writes

Use this opt-in method for one GET. Save the first response body alongside its ETag. A 304 has no replacement body. Both clients leave ordinary requests, pagination and writes on their existing single-attempt paths.

~~~js
const path = ['repos', 'Bloodstride-Labs', 'bloodframe']
const first = await client.getWithRetry(path, {maxAttempts: 2})
const next = await client.getWithRetry(path, {etag: first.etag ?? undefined})
const repo = next.status === 304 ? first.data : next.data
~~~

~~~python
path = ["repos", "Bloodstride-Labs", "bloodframe"]
first = client.get_with_retry(path, max_attempts=2)
latest = client.get_with_retry(path, etag=first.etag)
repo = first.data if latest.status == 304 else latest.data
~~~

Defaults are three total attempts and 30 seconds of cumulative sleep. Use maxWaitSeconds in JS or max_wait_seconds in Python. These limits exclude network time. Each request keeps its normal timeout. For 502, 503 and 504 the delay doubles from one second unless Retry-After provides a number of seconds. Rate-limited 403 and 429 responses require a numeric Retry-After or an exhausted quota with a valid reset timestamp. A required delay beyond the budget, an unsupported date header, a transport failure or an ordinary permission denial propagates the error. An AbortSignal in JS cancels the request or the pending wait.

## Inspect release artifacts without downloading them

Use a current source checkout. Omit the tag for the latest release, or pass an explicit tag to inspect a release candidate. List assets by numeric release ID and cap the number of pages.

~~~js
const release = await client.release('Bloodstride-Labs', 'maskstride', 'v0.3.0')
for await (const file of client.releaseAssets('Bloodstride-Labs', 'maskstride', release.data.id, {per_page: 50}, 2)) {
  console.log(file.name, file.size, file.digest)
}
~~~

~~~python
release = client.release('Bloodstride-Labs', 'maskstride', 'v0.3.0')
for file in client.release_assets('Bloodstride-Labs', 'maskstride', release.data['id'], {'per_page': 50}, 2):
    print(file['name'], file['size'], file.get('digest'))
~~~

These are read-only metadata requests. Some assets have no digest. Verify actual files separately before deployment.

## API

| Operation | JavaScript / TypeScript | Python |
| --- | --- | --- |
| Repository | repo(owner, repo) | repo(owner, repo) |
| Issue by number | issue(owner, repo, number) | issue(owner, repo, number) |
| List items | issues, pulls, releases, commits | issues, pulls, releases, commits |
| Open an issue | createIssue(owner, repo, body) | create_issue(owner, repo, body) |
| Post a comment | comment(owner, repo, number, text) | comment(owner, repo, number, text) |
| REST call | request(method, segments, options) | request(method, segments, query=…, body=…, etag=…) |
| List an array endpoint | paginate(segments, query, maxPages) | paginate(segments, query, max_pages) |

Pass raw path segments such as `['repos','owner','name','contributors']`. Query values are strings or integers. Unknown paths and invalid permissions are reported by GitHub. GET, POST, PUT, PATCH and DELETE are supported. A write sends a real request, so use a test repository and explicit authorization.

Single calls return status, parsed data, ETag, remaining quota, reset time, retry delay and request ID. JavaScript uses camelCase and Python uses snake_case. Conditional reads can return 304 with no body. HTTP failures throw GitHubError with status and response metadata. Transport failures propagate separately. Set timeout in milliseconds in JavaScript or seconds in Python.

List helpers yield individual entries across up to 20 pages by default. GitHub's issues endpoint also returns pull requests. The issues helper filters them after pagination, so a page can contribute zero results. Use pulls for PRs. Pass an explicit page cap for predictable request cost.

The API version defaults to 2026-03-10. Use the version option to override it. Credentials are opt-in via the token constructor option. On a trusted backend read the value from the environment. Never embed it in frontend source or URLs. Only api.github.com is accepted. Redirects are intentionally disabled. Update moved repo names explicitly. Respect Retry-After and rate-limit reset headers before retrying. The client never automatically replays a write.

[GitHub API versions](https://docs.github.com/en/rest/about-the-rest-api/api-versions) · [Pagination](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api)

## Test

```sh
node tests/check.mjs
python -m unittest discover -s tests
npx --yes --package typescript@5.9.3 tsc --strict --target es2022 --module nodenext --noEmit tests/types.mts
```

Tests inject local transports. They need no credentials and do not send write requests. Follow [the contributor guide](CONTRIBUTING.md) to rebuild both WebAssembly copies.

MIT licensed. This project is independent of GitHub.

## Inspect a pull request before reviewing

Call `await client.pullSummary(owner,repo,number,{maxPages:5})` in JavaScript or `client.pull_summary(owner, repo, number, max_pages=5)` in Python. Both read the files and reviews and recheck the head and base SHAs. A changed revision raises an error. The result lists incomplete resources in truncated when a page cap is hit or the file total disagrees. Treat an incomplete result as partial. Reviews may change independently of commits and this helper does not infer approval or merge eligibility.

Use pullFiles and pullReviews (Python pull_files and pull_reviews) for individual paginated reads. These helpers perform GET requests only.

## Find available contributor tasks

Use `await client.opportunities(['Bloodstride-Labs/timestride','Bloodstride-Labs/spanstride'],{requestBudget:4})` or Python `client.opportunities(['Bloodstride-Labs/timestride','Bloodstride-Labs/spanstride'], request_budget=4)`. The default label is good first issue. Both clients page in round-robin order and return unassigned open issues, the number of requests and incomplete repositories. Pull requests are excluded. Check each issue for discussion and linked work before claiming it. Reads never change assignments.

## Inspect checks for a specific commit

Use `await client.checkSummary(owner,repo,sha,{maxPages:5})` or `client.check_summary(owner, repo, sha, max_pages=5)`. Supply a full 40-character commit SHA. The read-only result includes latest check runs, pages fetched, initial total and a state. Duplicate runs, changing totals and truncated pages produce incomplete. No runs produce empty. Unfinished checks produce pending. A complete set passes only when every result is success. Other conclusions produce attention. This is a snapshot of check runs and does not include branch protection, reviews or legacy commit statuses.

## Inspect workflow jobs without starting a run

Call `await client.workflowJobs(owner,repo,runId,{maxPages:3})` or `client.workflow_jobs(owner,repo,run_id,max_pages=3)`. Both return jobs, pages read, the initial total and an incomplete flag. Use filter all to include earlier attempts. The default is latest. A job can have a null conclusion while queued. Check incomplete before acting on a result, especially on a busy repository where jobs may appear during pagination. These calls only read metadata.

## Resume a workflow history scan

Iterate `client.attemptPages(owner,repo,runId,{through:3,requests:2})` with for await in Node, or `client.attempt_pages(owner,repo,run_id,through=3,requests=2)` in Python. Supply a known final attempt number. Save each page’s next cursor after processing it. A null cursor marks completion. Resume with the same run and through bound, passing the cursor as resume. The limit counts page reads per invocation and never triggers workflow execution. Totals that change within a paged attempt fail the scan. Duplicate IDs are checked within one invocation. For a changing source persist processed IDs across restarts and prefer completed runs.

## Hand a workflow attempt from Python to Node

Store the last successfully processed page’s <code>next</code> object as JSON. Pass that object as resume to the other client with the same owner, repo, run ID and final attempt. A null next means complete. Page numbers start at one.

New mid-attempt cursors include jobIds, allowing both clients to reject a repeated job across a restart. A changed total also requires restarting that attempt. IDs reset between attempts. A checkpoint can hold up to 100,000 IDs. Legacy cursors without IDs are accepted but cannot detect duplicates from before the handoff. Treat cursor data as local application state and persist it only after processing the page.

Run <code>python -m unittest discover -s tests</code> with Node 22+ to exercise the 103-job fixture in both directions without a token or network access.
