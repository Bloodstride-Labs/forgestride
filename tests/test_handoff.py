import json
from pathlib import Path
import subprocess
import unittest
from forgestride import Client


def page(index, total=103, duplicate=False):
    path = "https://api.github.com/repos/example/demo/actions/runs/123/attempts/1/jobs"
    headers = {"Link": '<' + path + '?page=2&per_page=100>; rel="next"'} if index == 1 else {}
    jobs = [dict(id=i, run_id=123, run_attempt=1, name="job", status="completed",
                 conclusion="success") for i in (range(1, 101) if index == 1 else range(101, 104))]
    if duplicate:
        jobs[-1]["id"] = 1
    return dict(page=index, headers=headers, body=dict(total_count=total, jobs=jobs))


def node(data):
    return json.loads(subprocess.check_output(
        ["node", Path(__file__).with_name("handoff.mjs")], input=json.dumps(data),
        text=True, timeout=30))


def python(data):
    calls = []
    def reply(url, method, headers, body, timeout):
        calls.append(url)
        assert len(calls) == 1 and method == "GET" and "page="+str(data["page"]) in url
        return 200, data["headers"], json.dumps(data["body"]).encode()
    try:
        row, = Client(transport=reply).attempt_pages("example", "demo", 123,
                    through=1, resume=data.get("resume"), requests=1)
        return dict(calls=len(calls), **row)
    except ValueError as error:
        return dict(calls=len(calls), error=str(error))


class TestHandoff(unittest.TestCase):
    def test_transfer(self):
        for start, finish in [(python, node), (node, python)]:
            first = start(page(1))
            token = json.loads(json.dumps(first["next"]))
            self.assertEqual(first["calls"], 1)
            self.assertEqual(len(token["jobIds"]), 100)
            last = finish(dict(page(2), resume=token))
            self.assertIsNone(last["next"])
            self.assertEqual(last["calls"], 1)
            self.assertEqual([j["id"] for j in first["jobs"] + last["jobs"]], list(range(1, 104)))
            for source, message in [(page(2, 104), "changed attempt"), (page(2, duplicate=True), "duplicate job")]:
                self.assertIn(message, finish(dict(source, resume=token))["error"])
            for field, value in [("jobIds", [1]*100), ("expected", 100), ("page", 0)]:
                bad = finish(dict(page(2), resume={**token, field:value}))
                self.assertIn("error", bad)
                self.assertEqual(bad["calls"], 0)
