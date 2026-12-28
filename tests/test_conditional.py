import json
import unittest
from pathlib import Path

from forgestride import Client


class ConditionalReports(unittest.TestCase):
    def test_refresh_across_credentials_shrink_and_clear(self):
        fixtures = json.loads(Path(__file__).with_name("conditional.json").read_text())
        calls = []

        def transport(url, method, headers, data, timeout):
            row = fixtures.pop(0)
            self.assertEqual(headers.get("If-None-Match"), row.get("expected"))
            calls.append(url)
            meta = {}
            if row.get("next"):
                meta["Link"] = '<https://api.github.com/repos/o/r/contributors?page=2>; rel="next"'
            if row.get("tag"):
                meta["ETag"] = row["tag"]
            if row.get("skip"):
                meta["Cache-Control"] = "private, no-store"
            body = b"" if row["status"] == 304 else json.dumps([{"contributions": row["count"]}]).encode()
            return row["status"], meta, body

        a = Client("fixture-a", transport=transport)
        b = Client("fixture-b", transport=transport)
        def read(client):
            return client.contributor_report(["o/r"], conditional=True)["anonymous"]

        self.assertEqual([read(a) for _ in range(5)], [3, 6, 6, 3, 8])
        self.assertEqual(len(calls), 9)
        self.assertEqual(read(b), 1)
        self.assertEqual(read(b), 3)
        self.assertEqual(read(b), 3)
        b.clear_contributor_cache()
        with self.assertRaisesRegex(ValueError, "304 without"):
            read(b)
        self.assertFalse(fixtures)
