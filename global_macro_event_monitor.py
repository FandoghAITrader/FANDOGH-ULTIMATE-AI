"""Official-source macro event monitor for the PAPER trading system.

This module reads a small allow-list of central-bank RSS feeds. It uses
publication timestamps and titles only; it does not infer trade direction,
scrape article bodies, or claim comprehensive geopolitical coverage.
News events can reduce PAPER risk, but never independently create a trade or
force a directional LONG/SHORT decision.
"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import logging
import time
import xml.etree.ElementTree as ET

import requests

logger = logging.getLogger("FANDOGH_GLOBAL_MACRO")

FEED_SOURCES = (
    {
        "id": "FED_MONETARY_POLICY",
        "name": "Federal Reserve",
        "url": "https://www.federalreserve.gov/feeds/press_monetary.xml",
    },
    {
        "id": "ECB_PRESS",
        "name": "European Central Bank",
        "url": "https://www.ecb.europa.eu/rss/press.html",
    },
    {
        "id": "BOJ_NEWS",
        "name": "Bank of Japan",
        "url": "https://www.boj.or.jp/en/rss/whatsnew.xml",
    },
)

HIGH_IMPACT_TERMS = (
    "emergency", "financial stability", "systemic risk",
    "market dysfunction", "liquidity support", "bank failure",
    "unscheduled meeting", "extraordinary measures",
)
MEDIUM_IMPACT_TERMS = (
    "monetary policy", "interest rate", "policy rate", "inflation",
    "fomc", "statement on monetary policy", "rate decision",
    "outlook for economic activity and prices",
)


class GlobalMacroEventMonitor:
    """Conservative, timestamp-aware monitor of official policy headlines."""

    def __init__(
        self,
        session=None,
        sources=None,
        timeout=6,
        max_age_minutes=360,
        cache_seconds=300,
        now_provider=None,
    ):
        self.session = session or requests.Session()
        self.sources = tuple(sources or FEED_SOURCES)
        self.timeout = float(timeout)
        self.max_age = timedelta(minutes=float(max_age_minutes))
        self.cache_seconds = float(cache_seconds)
        self.now_provider = now_provider or (lambda: datetime.now(timezone.utc))
        if (
            self.timeout <= 0 or self.max_age.total_seconds() <= 0
            or self.cache_seconds < 0 or not self.sources
        ):
            raise ValueError("Invalid global macro monitor configuration")
        self._cached_at = None
        self._cached_result = None

    @staticmethod
    def _local_name(tag):
        return str(tag).rsplit("}", 1)[-1].lower()

    @staticmethod
    def _text(element, names):
        for child in list(element):
            if GlobalMacroEventMonitor._local_name(child.tag) in names:
                value = "".join(child.itertext()).strip()
                if value:
                    return value
        return None

    @staticmethod
    def _parse_time(value):
        if not value:
            return None
        text = str(value).strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = parsedate_to_datetime(text)
            except (TypeError, ValueError, OverflowError):
                return None
        if parsed is None:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    @staticmethod
    def _classify(title):
        normalized = " ".join(str(title).lower().split())
        if any(term in normalized for term in HIGH_IMPACT_TERMS):
            return "HIGH", "OFFICIAL_POLICY_OR_FINANCIAL_STABILITY_ALERT"
        if any(term in normalized for term in MEDIUM_IMPACT_TERMS):
            return "MEDIUM", "OFFICIAL_MACRO_POLICY_UPDATE"
        return None, None

    def _parse_feed(self, source, payload, now):
        if not isinstance(payload, (bytes, str)) or not payload:
            raise ValueError("Empty RSS payload")
        if len(payload) > 1_000_000:
            raise ValueError("RSS payload exceeds one megabyte")
        root = ET.fromstring(payload)
        events = []
        for element in root.iter():
            if self._local_name(element.tag) not in ("item", "entry"):
                continue
            title = self._text(element, {"title"})
            published = self._text(
                element, {"pubdate", "published", "updated", "date"}
            )
            link = self._text(element, {"link"})
            if not link:
                for child in list(element):
                    if self._local_name(child.tag) == "link":
                        link = child.attrib.get("href")
                        if link:
                            break
            timestamp = self._parse_time(published)
            if not title or timestamp is None:
                continue
            age = now - timestamp
            if age < timedelta(minutes=-5) or age > self.max_age:
                continue
            impact, reason = self._classify(title)
            if impact is None:
                continue
            events.append({
                "source_id": source["id"],
                "source": source["name"],
                "title": title[:300],
                "url": link,
                "published_at": timestamp.isoformat(),
                "age_minutes": round(max(0.0, age.total_seconds()) / 60.0, 1),
                "impact": impact,
                "reason": reason,
            })
        return events

    def assess(self, force_refresh=False):
        now_mono = time.monotonic()
        if (
            not force_refresh
            and self._cached_result is not None
            and self._cached_at is not None
            and now_mono - self._cached_at < self.cache_seconds
        ):
            return dict(self._cached_result)

        now = self.now_provider()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now = now.astimezone(timezone.utc)

        events = []
        successful_sources = []
        failed_sources = []
        seen = set()

        for source in self.sources:
            try:
                response = self.session.get(source["url"], timeout=self.timeout)
                response.raise_for_status()
                parsed = self._parse_feed(source, response.content, now)
                successful_sources.append(source["id"])
                for event in parsed:
                    key = (event["source_id"], event["url"] or event["title"])
                    if key not in seen:
                        seen.add(key)
                        events.append(event)
            except Exception as error:
                failed_sources.append(source["id"])
                logger.warning(
                    "Macro feed unavailable: %s (%s)",
                    source.get("id", "UNKNOWN"), error,
                )

        events.sort(
            key=lambda item: (
                0 if item["impact"] == "HIGH" else 1,
                -item["age_minutes"],
            )
        )
        high_count = sum(1 for event in events if event["impact"] == "HIGH")
        medium_count = sum(1 for event in events if event["impact"] == "MEDIUM")

        if high_count:
            status, multiplier = "WATCH", 0.5
        elif medium_count:
            status, multiplier = "WATCH", 0.75
        elif not successful_sources:
            status, multiplier = "UNKNOWN", 0.75
        elif failed_sources:
            status, multiplier = "DEGRADED", 0.9
        else:
            status, multiplier = "NORMAL", 1.0

        result = {
            "status": status,
            "risk_multiplier": multiplier,
            "successful_sources": successful_sources,
            "failed_sources": failed_sources,
            "events": events[:20],
            "high_impact_count": high_count,
            "medium_impact_count": medium_count,
            "checked_at": now.isoformat(),
            "mode": "PAPER_ONLY",
            "directional_bias": None,
            "coverage_note": (
                "Official central-bank policy headlines only; "
                "not comprehensive global or geopolitical news coverage."
            ),
        }
        self._cached_at = now_mono
        self._cached_result = result
        return dict(result)
