"""Read-only coordinator for PAPER edge and rejected-opportunity evidence.

The coordinator joins research outputs only. It never changes strategy weights,
signal thresholds, position sizing, risk limits, or order state.
"""
from edge_quality_engine import evaluate_edge_quality


class PaperResearchCoordinator:
    MODE = "PAPER_ONLY"

    def evaluate(self, closed_and_open_records, opportunity_audit):
        if not isinstance(closed_and_open_records, (list, tuple)):
            raise TypeError("closed_and_open_records must be a list or tuple")

        paper_records = [
            record for record in closed_and_open_records
            if isinstance(record, dict) and record.get("mode") == self.MODE
        ]
        edge_quality = evaluate_edge_quality(paper_records)
        replay_summary = None
        replay_status = "UNAVAILABLE"

        replay_method = getattr(opportunity_audit, "replay_summary", None)
        if callable(replay_method):
            try:
                replay_summary = replay_method()
                if (
                    isinstance(replay_summary, dict)
                    and replay_summary.get("mode") == self.MODE
                ):
                    replay_status = "OK"
                else:
                    replay_summary = {
                        "mode": self.MODE,
                        "status": "INVALID_REPLAY_SUMMARY",
                    }
                    replay_status = "DEGRADED"
            except Exception:
                replay_summary = {
                    "mode": self.MODE,
                    "status": "REPLAY_SUMMARY_FAILED",
                }
                replay_status = "DEGRADED"

        return {
            "engine": "PAPER_RESEARCH_COORDINATOR_V1",
            "mode": self.MODE,
            "status": "OK" if replay_status == "OK" else "DEGRADED",
            "read_only": True,
            "automatic_adaptation": False,
            "live_orders": False,
            "paper_record_count": len(paper_records),
            "edge_quality": edge_quality,
            "rejected_opportunity_replay": replay_summary,
            "component_status": {
                "edge_quality": "OK",
                "rejected_opportunity_replay": replay_status,
            },
            "policy": (
                "Research outputs are descriptive PAPER evidence only. "
                "They do not authorize strategy promotion, signal changes, "
                "risk changes, or live execution."
            ),
        }
