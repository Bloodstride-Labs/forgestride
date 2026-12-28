import json
import unittest
from forgestride import Client, GitHubError


class TestClient(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.queue = []
        def fake(url, method, headers, data, timeout):
            self.sent.append((url, method, headers, data))
            return self.queue.pop(0)
        self.client = Client('test-only', transport=fake)

    def test_release_assets(self):
        next_link = '<https://api.github.com/repos/o/r/releases/81/assets?page=2>; rel="next"'
        self.queue.extend([(200, {}, b'{"id":81}'), (200, {}, b'{"id":81}'),
                           (200, {"Link": next_link}, b'[{"name":"a"}]'), (200, {}, b'[{"name":"b"}]')])
        release = self.client.release("o", "r")
        self.client.release("o", "r", "versions/one")
        self.assertTrue(self.sent[0][0].endswith("/releases/latest"))
        self.assertTrue(self.sent[1][0].endswith("/releases/tags/versions%2Fone"))
        items = list(self.client.release_assets("o","r",release.data["id"], max_pages=2))
        self.assertEqual([a["name"] for a in items], ["a", "b"])
        with self.assertRaises(ValueError):
            self.client.release_assets("o","r",True)
        self.assertEqual([row[1] for row in self.sent], ["GET"] * 4)

    def test_pagination(self):
        self.queue.extend([(200, {'Link': '<https://api.github.com/repos/o/r/issues?page=2>; rel="next", <https://api.github.com/last>; rel="last"'},
                            b'[{"number":1},{"number":2,"pull_request":{}}]'),
                           (200, {}, b'[{"number":3}]')])
        self.assertEqual([x['number'] for x in self.client.issues('o','r',{'labels':'help wanted/✓','per_page':2})], [1,3])
        self.assertEqual(self.sent[0][0], 'https://api.github.com/repos/o/r/issues?labels=help%20wanted%2F%E2%9C%93&per_page=2')
        self.assertEqual(self.sent[1][0], 'https://api.github.com/repos/o/r/issues?page=2')
        self.assertEqual(self.sent[0][2]['Authorization'], 'Bearer test-only')

    def test_contributors(self):
        link = {'Link': '<https://api.github.com/repos/o/r/contributors?page=2>; rel="next"'}
        self.queue.extend([(200, link, b'[{"login":"tester","contributions":5}]'),
                           (200, {}, b'[{"contributions":1}]')])
        people = list(self.client.contributors('o', 'r', {'anon': 1}, max_pages=2))
        self.assertEqual([p.get('login', 'Anonymous') for p in people], ['tester', 'Anonymous'])
        self.assertTrue(self.sent[0][0].endswith('/contributors?anon=1'))
        self.queue.extend([(200, {}, b'[]'), (200, link, b'[{"contributions":2}]')])
        self.assertEqual(list(self.client.contributors('o', 'r')), [])
        self.assertEqual(len(list(self.client.contributors('o', 'r', max_pages=1))), 1)

    def test_writes(self):
        self.queue.extend([(201,{},b'{"number":12}'),(201,{},b'{"id":42}')])
        self.client.create_issue('o','r',{'title':'Example'})
        self.client.comment('o','r',12,'Thanks')
        self.assertEqual(self.sent[0][1],'POST')
        self.assertEqual(self.sent[1][0],'https://api.github.com/repos/o/r/issues/12/comments')
        self.assertEqual(json.loads(self.sent[1][3]),{'body':'Thanks'})

    def test_rate_limit_and_etag(self):
        self.queue.extend([(429,{'Retry-After':'60'},b'{"message":"slow down"}'),(304,{},b'')])
        with self.assertRaises(GitHubError) as failure:
            self.client.repo('o','r')
        self.assertEqual(failure.exception.response.retry_after,'60')
        self.assertEqual(self.client.request('GET',['repos','o','r'],etag='"abc"').status,304)
        self.assertEqual(self.sent[-1][2]['If-None-Match'],'"abc"')

    def test_origin_loop_and_validation(self):
        for url in ['https://other.invalid/a','https://api.github.com/repos/o/r/pulls']:
            self.queue.append((200,{'Link':'<'+url+'>; rel="next"'},b'[]'))
            count = len(self.sent)
            with self.assertRaises(ValueError):
                list(self.client.pulls('o','r'))
            self.assertEqual(len(self.sent),count+1)
        with self.assertRaises(ValueError):
            self.client.repo('..','r')
        with self.assertRaises(ValueError):
            list(self.client.issues('o','r',{'per_page':101}))

    def test_conditional_retry_budget(self):
        from unittest.mock import patch
        path = ['repos', 'org', 'a']
        self.queue.extend([(503, {}, b'{}'),
                           (429, {'Retry-After':'2'}, b'{}'),
                           (304, {}, b'')])
        with patch('forgestride.time.sleep') as pause:
            result = self.client.get_with_retry(path, etag='"saved"', max_wait_seconds=3)
            self.assertEqual(result.status, 304)
            self.assertEqual([call.args[0] for call in pause.call_args_list], [1, 2])
            self.assertTrue(all(r[2]['If-None-Match']=='"saved"' for r in self.sent))
        self.queue.extend([(429, {'Retry-After':'2'}, b'{}'), (403, {}, b'{}')])
        for status in (429, 403):
            with self.assertRaises(GitHubError) as failure:
                self.client.get_with_retry(path, max_wait_seconds=1)
            self.assertEqual(failure.exception.status, status)
        with self.assertRaises(ValueError):
            self.client.get_with_retry(path, max_attempts=6)
        self.assertEqual(len(self.sent), 5)

    def test_quota_reset_takes_precedence(self):
        from unittest.mock import patch
        self.queue.extend([(403, {'Retry-After':'1', 'X-RateLimit-Remaining':'0',
                                  'X-RateLimit-Reset':'110'}, b'{}'), (200, {}, b'{}')])
        with patch('forgestride.time.sleep') as pause, patch('forgestride.time.time', return_value=100):
            self.client.get_with_retry(['repos','org','a'])
            pause.assert_called_once_with(10)

    def test_write_rejections_are_never_replayed(self):
        for write in (lambda: self.client.create_issue('o','r',{'title':'test'}),
                      lambda: self.client.comment('o','r',1,'text')):
            calls = len(self.sent)
            self.queue.append((403, {'Retry-After':'60'}, b'{}'))
            with self.assertRaises(GitHubError) as failure:
                write()
            self.assertEqual(failure.exception.status, 403)
            self.assertEqual(failure.exception.response.retry_after, '60')
            self.assertEqual(len(self.sent), calls + 1)

    def test_page_caps_before_filtering(self):
        link = {'Link':'<https://api.github.com/repos/o/r/issues?page=2>; rel="next"'}
        self.queue.append((200, link, b'[{"pull_request":{}}]'))
        self.assertEqual(list(self.client.issues('o','r',max_pages=1)), [])
        self.assertEqual(len(self.sent), 1)
        people = [{'contributions':1},{'login':'a<b>&','contributions':4}]
        link = {'Link':'<https://api.github.com/repos/o/r/contributors?page=2>; rel="next"'}
        self.queue.append((200, link, json.dumps(people).encode()))
        self.assertEqual(list(self.client.contributors('o','r',{'anon':1},1)), people)
        self.assertEqual(len(self.sent), 2)

    def test_pull_summary(self):
        metadata = b'{"head":{"sha":"a"},"base":{"sha":"b"},"changed_files":2}'
        for last in (metadata, metadata.replace(b'"a"', b'"c"')):
            self.queue.extend([(200, {}, metadata), (200, {}, b'[{"filename":"src"}]'),
                               (200, {}, b'[]'), (200, {}, last)])
            if last == metadata:
                result = self.client.pull_summary('o', 'r', 7)
                self.assertEqual(result['truncated'], ['files'])
            else:
                with self.assertRaisesRegex(ValueError, 'changed'):
                    self.client.pull_summary('o', 'r', 7)
        self.assertTrue(all(row[1] == 'GET' for row in self.sent))
        with self.assertRaises(ValueError):
            self.client.pull_files('o', 'r', False)

    def test_opportunity_budget(self):
        issue = dict(number=5, state="open", title="Try", assignees=[])
        self.queue.extend([
            (200, {"Link": '<https://api.github.com/repos/a/b/issues?page=2>; rel="next"'},
             json.dumps([issue, issue, dict(issue, number=6, pull_request={})]).encode()),
            (200, {}, json.dumps([dict(issue, assignees=[{}])]).encode())])
        result = self.client.opportunities(["a/b", "a/c"], request_budget=2)
        self.assertEqual(result["tasks"], [dict(repository="a/b", number=5, title="Try")])
        self.assertEqual(result["incomplete"], ["a/b"])
        self.assertIn("/a/c/issues", self.sent[1][0])
        with self.assertRaises(ValueError):
            self.client.opportunities(["a/b", "A/B"])

    def test_commit_check_reports(self):
        sha = "a"*40
        row = dict(id=1, name="unit", head_sha=sha, status="completed", conclusion="success")
        for count, runs, state in [(0, [], "empty"), (1, [row], "success"),
                                   (1, [dict(row, conclusion="failure")], "attention"),
                                   (1, [dict(row, status="queued", conclusion=None)], "pending"),
                                   (2, [row, row], "incomplete"), (2, [row], "incomplete")]:
            self.queue.append((200, {}, json.dumps(dict(total_count=count, check_runs=runs)).encode()))
            self.assertEqual(self.client.check_summary("o", "r", sha)["state"], state)
        with self.assertRaises(ValueError):
            self.client.check_summary("o", "r", "main")

    def test_workflow_jobs(self):
        from pathlib import Path
        first, last = json.loads(Path(__file__).with_name("jobs.json").read_text())
        link = {"Link": '<https://api.github.com/repos/o/r/actions/runs/9/jobs?page=2>; rel="next"'}
        self.queue.extend((200, headers, json.dumps(data).encode()) for headers, data in [
            (link, first), ({}, last), (link, first), ({}, {"total_count": 0, "jobs": []}),
            ({}, {"jobs": []}), ({}, first)])
        report = self.client.workflow_jobs("o", "r", 9)
        self.assertEqual([job["id"] for job in report["jobs"]], [41, 42])
        self.assertFalse(report["incomplete"])
        self.assertTrue(self.client.workflow_jobs("o", "r", 9, max_pages=1)["incomplete"])
        self.assertEqual(self.client.workflow_jobs("o", "r", 9)["jobs"], [])
        for run_id in (9, 10):
            with self.assertRaises(TypeError):
                self.client.workflow_jobs("o", "r", run_id)

    def test_attempt_resume(self):
        job = dict(id=44,run_id=9,run_attempt=2,name='test',status='completed',conclusion='success')
        self.queue.extend((200, {}, json.dumps(dict(total_count=len(jobs), jobs=jobs)).encode())
                          for jobs in ([], [job], [job,job]))
        first, = self.client.attempt_pages('org','lib',9,through=2,requests=1)
        cursor = first['next']
        with self.assertRaises(ValueError):
            next(self.client.attempt_pages('org','other',9,through=2,resume=cursor))
        last, = self.client.attempt_pages('org','lib',9,through=2,resume=cursor)
        self.assertIsNone(last['next'])
        with self.assertRaises(ValueError):
            next(self.client.attempt_pages('org','lib',9,through=2,resume=cursor))
        self.assertTrue(all(x[1]=='GET' for x in self.sent))
