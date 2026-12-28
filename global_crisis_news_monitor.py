"""Cross-source global crisis headline radar for conservative PAPER risk control.

Only fresh headlines from a fixed public RSS allow-list are read. A category
is corroborated only when at least two independent publishers share a
non-generic anchor token in fresh headlines. Headlines never determine trade
direction and never independently HALT the strategy.
"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import logging
import re
import time
import xml.etree.ElementTree as ET

import requests

logger = logging.getLogger("FANDOGH_GLOBAL_CRISIS")

CRISIS_FEEDS = (
    {
        "id": "UN_NEWS",
        "name": "UN News",
        "url": "https://news.un.org/feed/subscribe/en/news/all/rss.xml",
    },
    {
        "id": "BBC_WORLD",
        "name": "BBC World",
        "url": "https://feeds.bbci.co.uk/news/world/rss.xml",
    },
    {
        "id": "ALJAZEERA_WORLD",
        "name": "Al Jazeera",
        "url": "https://www.aljazeera.com/xml/rss/all.xml",
    },
)

CATEGORY_TERMS = {
    "ARMED_CONFLICT": (
        "armed conflict", "airstrike", "air strike", "missile strike",
        "military strike", "invasion", "ceasefire", "hostilities",
        "bombing", "missile attack", "troops killed", "war",
    ),
    "SANCTIONS_AND_TRADE": (
        "sanctions", "embargo", "export ban", "trade ban",
        "asset freeze", "trade restrictions",
    ),
    "SHIPPING_AND_ENERGY": (
        "strait of hormuz", "red sea", "suez canal", "shipping lane",
        "blockade", "oil supply", "gas supply", "oil tanker",
        "energy infrastructure", "pipeline attack",
    ),
    "SYSTEMIC_FINANCIAL": (
        "bank collapse", "bank failure", "banking crisis",
        "financial crisis", "liquidity crisis", "sovereign default",
        "debt default", "capital controls",
    ),
    "MAJOR_NATURAL_DISASTER": (
        "earthquake", "tsunami", "hurricane", "cyclone",
        "major flooding", "flash floods", "wildfire", "volcano eruption",
    ),
    "CRITICAL_INFRASTRUCTURE_CYBER": (
        "cyberattack", "cyber attack", "ransomware attack",
        "power grid", "critical infrastructure", "national internet outage",
    ),
}

STOP_WORDS = {
    "about", "after", "amid", "among", "against", "around", "before",
    "between", "breaking", "could", "from", "have", "into", "latest",
    "more", "over", "said", "says", "that", "their", "there", "these",
    "they", "this", "those", "under", "with", "without", "world",
    "news", "update", "live", "report", "reports", "official", "major",
    "crisis", "attack", "attacks", "war", "conflict", "military",
    "sanctions", "bank", "banks", "financial", "energy", "supply",
    "earthquake", "flood", "flooding", "cyberattack", "cyber",
    "missile", "missiles", "strike", "strikes", "airstrike", "airstrikes",
    "air", "attack", "attacks", "bombing", "bombings", "invasion",
    "ceasefire", "hostilities", "embargo", "sanctions", "blockade",
    "reported", "reportedly", "near", "region", "regions", "area",
    "areas", "city", "cities", "country", "countries", "officials",
    "authorities", "forces", "government", "killed", "injured",
    "hit", "hits", "warns", "warning", "situation",
}


class GlobalCrisisNewsMonitor:
    """Detect fresh, corroborated global-risk headlines without sentiment trading."""

    def __init__(
        self,
        session=None,
        sources=None,
        timeout=6,
        max_age_minutes=120,
        cache_seconds=300,
        now_provider=None,
    ):
        self.session = session or requests.Session()
        self.sources = tuple(sources or CRISIS_FEEDS)
        self.timeout = float(timeout)
        self.max_age = timedelta(minutes=float(max_age_minutes))
        self.cache_seconds = float(cache_seconds)
        self.now_provider = now_provider or (lambda: datetime.now(timezone.utc))
        if (
            self.timeout <= 0 or self.max_age.total_seconds() <= 0
            or self.cache_seconds < 0 or not self.sources
        ):
            raise ValueError("Invalid global crisis monitor configuration")
        self._cached_at = None
        self._cached_result = None

    @staticmethod
    def _local_name(tag):
        return str(tag).rsplit("}", 1)[-1].lower()

    @staticmethod
    def _text(element, names):
        for child in list(element):
            if GlobalCrisisNewsMonitor._local_name(child.tag) in names:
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
    def _categories(title):
        normalized = " ".join(str(title).lower().split())

        def matches(term):
            if " " in term:
                return term in normalized
            return re.search(r"\\b" + re.escape(term) + r"\\b", normalized) is not None

        return [
            category for category, terms in CATEGORY_TERMS.items()
            if any(matches(term) for term in terms)
        ]

    @staticmethod
    def _anchors(title):
        tokens = set(re.findall(r"[a-z0-9]{4,}", str(title).lower()))
        return tokens - STOP_WORDS

    def _parse_feed(self, source, payload, now):
        if not isinstance(payload, (bytes, str)) or not payload:
            raise ValueError("Empty crisis-news RSS payload")
        if len(payload) > 1_500_000:
            raise ValueError("Crisis-news RSS payload exceeds size limit")
        root = ET.fromstring(payload)
        articles = []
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
            categories = self._categories(title)
            if not categories:
                continue
            articles.append({
                "source_id": source["id"],
                "source": source["name"],
                "title": " ".join(title.split())[:260],
                "url": link,
                "published_at": timestamp.isoformat(),
                "age_minutes": round(max(0.0, age.total_seconds()) / 60.0, 1),
                "categories": categories,
                "anchors": sorted(self._anchors(title)),
            })
        return articles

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

        articles = []
        successful_sources = []
        failed_sources = []
        seen = set()
        for source in self.sources:
            try:
                response = self.session.get(source["url"], timeout=self.timeout)
                response.raise_for_status()
                successful_sources.append(source["id"])
                for article in self._parse_feed(source, response.content, now):
                    key = (article["source_id"], article["url"] or article["title"])
                    if key not in seen:
                        seen.add(key)
                        articles.append(article)
            except Exception as error:
                failed_sources.append(source["id"])
                logger.warning(
                    "Global crisis feed unavailable: %s (%s)",
                    source.get("id", "UNKNOWN"), error,
                )

        # A category is corroborated only when distinct publishers have fresh
        # headlines sharing at least one non-generic anchor token.
        category_groups = {}
        for article in articles:
            for category in article["categories"]:
                group = category_groups.setdefault(category, {
                    "articles": [], "anchor_sources": {},
                })
                group["articles"].append(article)
                for anchor in article["anchors"]:
                    group["anchor_sources"].setdefault(anchor, set()).add(
                        article["source_id"]
                    )

        events = []
        for category, group in category_groups.items():
            corroborating_anchors = sorted(
                anchor for anchor, source_ids in group["anchor_sources"].items()
                if len(source_ids) >= 2
            )
            source_ids = sorted({
                article["source_id"] for article in group["articles"]
            })
            if corroborating_anchors:
                corroborated_source_ids = sorted({
                    source_id
                    for anchor in corroborating_anchors
                    for source_id in group["anchor_sources"][anchor]
                })
                selected_articles = [
                    article for article in group["articles"]
                    if article["source_id"] in corroborated_source_ids
                ]
                events.append({
                    "category": category,
                    "confidence": "CORROBORATED",
                    "source_count": len(corroborated_source_ids),
                    "sources": sorted({
                        article["source"] for article in selected_articles
                    }),
                    "anchors": corroborating_anchors[:8],
                    "headlines": [
                        {
                            "source": article["source"],
                            "title": article["title"],
                            "url": article["url"],
                            "published_at": article["published_at"],
                            "age_minutes": article["age_minutes"],
                        }
                        for article in sorted(
                            selected_articles, key=lambda x: x["age_minutes"]
                        )[:3]
                    ],
                })
            elif source_ids:
                latest_articles = sorted(
                    group["articles"], key=lambda x: x["age_minutes"]
                )[:3]
                confidence = (
                    "SINGLE_SOURCE" if len(source_ids) == 1
                    else "UNCONFIRMED_MULTI_SOURCE"
                )
                events.append({
                    "category": category,
                    "confidence": confidence,
                    "source_count": len(source_ids),
                    "sources": sorted({
                        article["source"] for article in latest_articles
                    }),
                    "anchors": [],
                    "headlines": [{
                        "source": article["source"],
                        "title": article["title"],
                        "url": article["url"],
                        "published_at": article["published_at"],
                        "age_minutes": article["age_minutes"],
                    } for article in latest_articles],
                })

        events.sort(key=lambda event: (
            0 if event["confidence"] == "CORROBORATED" else 1,
            min(
                headline["age_minutes"]
                for headline in event["headlines"]
            ),
        ))
        corroborated = sum(
            1 for event in events if event["confidence"] == "CORROBORATED"
        )
        single_source = sum(
            1 for event in events if event["confidence"] == "SINGLE_SOURCE"
        )
        unconfirmed_multi_source = sum(
            1 for event in events
            if event["confidence"] == "UNCONFIRMED_MULTI_SOURCE"
        )

        if corroborated:
            status, multiplier = "WATCH", 0.55
        elif single_source or unconfirmed_multi_source:
            status, multiplier = "WATCH", 0.9
        elif not successful_sources:
            status, multiplier = "UNKNOWN", 0.9
        elif failed_sources:
            status, multiplier = "DEGRADED", 0.97
        else:
            status, multiplier = "NORMAL", 1.0

        result = {
            "status": status,
            "risk_multiplier": multiplier,
            "successful_sources": successful_sources,
            "failed_sources": failed_sources,
            "events": events[:10],
            "corroborated_event_count": corroborated,
            "single_source_event_count": single_source,
            "unconfirmed_multi_source_event_count": unconfirmed_multi_source,
            "checked_at": now.isoformat(),
            "mode": "PAPER_ONLY",
            "directional_bias": None,
            "coverage_note": (
                "Headline-only monitoring with cross-publisher corroboration; "
                "not a complete or authoritative real-time geopolitical feed."
            ),
        }
        self._cached_at = now_mono
        self._cached_result = result
        return dict(result)
