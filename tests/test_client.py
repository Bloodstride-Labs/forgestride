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
