import unittest
from datetime import datetime, timezone

from global_macro_event_monitor import GlobalMacroEventMonitor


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


class GlobalMacroEventMonitorTests(unittest.TestCase):
    NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)

    def setUp(self):
        self.sources = [
            {"id": "FED", "name": "Federal Reserve", "url": "https://fed.example/rss"},
            {"id": "ECB", "name": "ECB", "url": "https://ecb.example/rss"},
        ]

    def monitor(self, payloads, fail=False):
        return GlobalMacroEventMonitor(
            session=FakeSession(payloads, fail=fail),
            sources=self.sources,
            now_provider=lambda: self.NOW,
            cache_seconds=0,
        )

    def test_official_emergency_headline_triggers_high_watch(self):
        xml = b"""<rss><channel><item>
          <title>Emergency liquidity support announced</title>
          <pubDate>Mon, 28 Dec 2026 11:55:00 GMT</pubDate>
          <link>https://fed.example/event</link>
        </item></channel></rss>"""
        result = self.monitor({self.sources[0]["url"]: xml}).assess()
        self.assertEqual(result["status"], "WATCH")
        self.assertEqual(result["risk_multiplier"], 0.5)
        self.assertEqual(result["high_impact_count"], 1)
        self.assertIsNone(result["directional_bias"])

    def test_official_policy_headline_triggers_medium_watch(self):
        xml = b"""<rss><channel><item>
          <title>Monetary policy statement released</title>
          <pubDate>Mon, 28 Dec 2026 11:50:00 GMT</pubDate>
          <link>https://fed.example/policy</link>
        </item></channel></rss>"""
        result = self.monitor({self.sources[0]["url"]: xml}).assess()
        self.assertEqual(result["status"], "WATCH")
        self.assertEqual(result["risk_multiplier"], 0.75)
        self.assertEqual(result["medium_impact_count"], 1)

    def test_stale_headlines_are_ignored(self):
        xml = b"""<rss><channel><item>
          <title>Emergency financial stability measures</title>
          <pubDate>Mon, 28 Dec 2026 01:00:00 GMT</pubDate>
          <link>https://fed.example/old</link>
        </item></channel></rss>"""
        result = self.monitor({source["url"]: xml for source in self.sources}).assess()
        self.assertEqual(result["status"], "NORMAL")
        self.assertEqual(result["events"], [])

    def test_all_feeds_unavailable_is_unknown_and_reduces_risk(self):
        result = self.monitor({}, fail=True).assess()
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["risk_multiplier"], 0.75)

    def test_partial_feed_failure_is_degraded(self):
        xml = b"<rss><channel></channel></rss>"
        result = self.monitor({self.sources[0]["url"]: xml}).assess()
        self.assertEqual(result["status"], "DEGRADED")
        self.assertEqual(result["risk_multiplier"], 0.9)
        self.assertEqual(result["successful_sources"], ["FED"])
        self.assertEqual(result["failed_sources"], ["ECB"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
