import unittest
from datetime import datetime, timezone

from global_crisis_news_monitor import GlobalCrisisNewsMonitor


class FakeResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        return None


class FakeSession:
    def __init__(self, payloads=None, fail=False):
        self.payloads = payloads or {}
        self.fail = fail

    def get(self, url, timeout):
        if self.fail or url not in self.payloads:
            raise RuntimeError("feed unavailable")
        return FakeResponse(self.payloads[url])


class GlobalCrisisNewsMonitorTests(unittest.TestCase):
    NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)

    def setUp(self):
        self.sources = [
            {"id": "BBC", "name": "BBC World", "url": "https://bbc.example/rss"},
            {"id": "AJ", "name": "Al Jazeera", "url": "https://aj.example/rss"},
            {"id": "UN", "name": "UN News", "url": "https://un.example/rss"},
        ]

    def monitor(self, payloads=None, fail=False):
        return GlobalCrisisNewsMonitor(
            session=FakeSession(payloads, fail=fail),
            sources=self.sources,
            now_provider=lambda: self.NOW,
            cache_seconds=0,
        )

    @staticmethod
    def feed(title, published="Mon, 28 Dec 2026 11:55:00 GMT"):
        return (
            "<rss><channel><item><title>" + title + "</title><pubDate>"
            + published + "</pubDate><link>https://news.example/story</link>"
            "</item></channel></rss>"
        ).encode()

    def test_two_publishers_with_shared_anchor_corroborate_conflict(self):
        payloads = {
            self.sources[0]["url"]: self.feed(
                "Missile strikes reported near Kyiv as Russia escalates"
            ),
            self.sources[1]["url"]: self.feed(
                "Russia missile attack hits Kyiv region"
            ),
            self.sources[2]["url"]: b"<rss><channel></channel></rss>",
        }
        result = self.monitor(payloads).assess()
        self.assertEqual(result["status"], "WATCH")
        self.assertEqual(result["risk_multiplier"], 0.55)
        self.assertEqual(result["corroborated_event_count"], 1)
        self.assertEqual(result["events"][0]["confidence"], "CORROBORATED")
        self.assertIsNone(result["directional_bias"])

    def test_single_publisher_is_not_marked_corroborated(self):
        payloads = {
            self.sources[0]["url"]: self.feed(
                "Major earthquake strikes coastal region"
            ),
            self.sources[1]["url"]: b"<rss><channel></channel></rss>",
            self.sources[2]["url"]: b"<rss><channel></channel></rss>",
        }
        result = self.monitor(payloads).assess()
        self.assertEqual(result["status"], "WATCH")
        self.assertEqual(result["risk_multiplier"], 0.9)
        self.assertEqual(result["single_source_event_count"], 1)
        self.assertEqual(result["events"][0]["confidence"], "SINGLE_SOURCE")

    def test_unrelated_headlines_do_not_corroborate_without_shared_anchor(self):
        payloads = {
            self.sources[0]["url"]: self.feed(
                "Missile strike reported near Kyiv in Ukraine"
            ),
            self.sources[1]["url"]: self.feed(
                "Missile attack reported near Gaza in Palestine"
            ),
            self.sources[2]["url"]: b"<rss><channel></channel></rss>",
        }
        result = self.monitor(payloads).assess()
        self.assertEqual(result["corroborated_event_count"], 0)
        self.assertEqual(result["single_source_event_count"], 0)
        self.assertEqual(result["unconfirmed_multi_source_event_count"], 1)
        self.assertEqual(result["events"][0]["confidence"], "UNCONFIRMED_MULTI_SOURCE")
        self.assertEqual(result["risk_multiplier"], 0.9)

    def test_stale_crisis_headlines_are_ignored(self):
        old = "Mon, 28 Dec 2026 08:00:00 GMT"
        payloads = {
            source["url"]: self.feed("Bank failure triggers financial crisis", old)
            for source in self.sources
        }
        result = self.monitor(payloads).assess()
        self.assertEqual(result["status"], "NORMAL")
        self.assertEqual(result["events"], [])


    def test_generic_substrings_do_not_trigger_conflict_category(self):
        payloads = {
            self.sources[0]["url"]: self.feed(
                "Award ceremony draws crowds across the country"
            ),
            self.sources[1]["url"]: b"<rss><channel></channel></rss>",
            self.sources[2]["url"]: b"<rss><channel></channel></rss>",
        }
        result = self.monitor(payloads).assess()
        self.assertEqual(result["events"], [])
        self.assertEqual(result["status"], "NORMAL")

    def test_all_sources_unavailable_is_unknown(self):
        result = self.monitor(fail=True).assess()
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["risk_multiplier"], 0.9)

    def test_partial_source_failure_is_degraded_without_events(self):
        payloads = {
            self.sources[0]["url"]: b"<rss><channel></channel></rss>",
        }
        result = self.monitor(payloads).assess()
        self.assertEqual(result["status"], "DEGRADED")
        self.assertEqual(result["risk_multiplier"], 0.97)


if __name__ == "__main__":
    unittest.main(verbosity=2)
