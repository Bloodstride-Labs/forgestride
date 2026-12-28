import json
import unittest
from pathlib import Path

from forgestride import Client


class Reports(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(Path(__file__).with_name("report.json").read_text())
        self.pages = []
        self.calls = []

        def transport(url, method, headers, data, timeout):
            self.assertEqual(method, "GET")
            self.calls.append(url)
            page = self.pages.pop(0)
            if page.get("status") == 204:
                return 204, {}, b""
            link = {"Link": f'<{page["next"]}>; rel="next"'} if page.get("next") else {}
            return 200, link, json.dumps(page["rows"]).encode()

        self.client = Client(transport=transport)

    def test_parity_and_global_cap(self):
        self.pages.extend(self.fixture["pages"])
        report = self.client.contributor_report(self.fixture["repositories"], request_budget=3, max_pages=2)
        self.assertEqual(report, self.fixture["expected"])
        self.assertEqual(len(self.calls), 3)
        self.assertIn("anon=1&per_page=100", self.calls[0])

    def test_preflight_and_per_repo_cap(self):
        with self.assertRaises(ValueError):
            self.client.contributor_report(["org/a", "ORG/A"])
        with self.assertRaises(ValueError):
            self.client.contributor_report(["org/a"], request_budget=0)
        self.assertFalse(self.calls)
        self.pages.extend([self.fixture["pages"][0], {"status": 204}])
        report = self.client.contributor_report(["org/a", "org/b"], max_pages=1)
        self.assertEqual([r["truncated"] for r in report["coverage"]], [True, False])
        self.pages.append({"status": 204})
        self.assertEqual(self.client.contributor_report(["org/a"])["accounts"], [])

    def test_repeated_accounts_overflow_and_loop(self):
        self.pages.append({"rows": [{"id": 1, "contributions": 1}] * 2})
        with self.assertRaisesRegex(ValueError, "repeated"):
            self.client.contributor_report(["org/a"])
        self.pages.extend([{"rows": [{"id": 3, "contributions": n}]} for n in (2**53-1, 1)])
        with self.assertRaisesRegex(ValueError, "overflowing"):
            self.client.contributor_report(["org/a", "org/b"])
        self.pages.append({"rows": [], "next": "https://api.github.com/repos/org/a/contributors?anon=1&per_page=100"})
        with self.assertRaisesRegex(ValueError, "loop"):
            self.client.contributor_report(["org/a"])
