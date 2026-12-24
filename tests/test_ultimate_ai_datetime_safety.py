
import unittest
from datetime import datetime, timezone

from ultimate_ai import UltimateAI


class TestUltimateAIDatetimeSafety(unittest.TestCase):

    def test_parse_utc_iso_datetime(self):
        result = UltimateAI.parse_datetime(
            "2026-12-24T06:05:11+00:00"
        )
        self.assertEqual(
            result,
            datetime(2026, 12, 24, 6, 5, 11,
                     tzinfo=timezone.utc)
        )

    def test_parse_z_suffix_as_utc(self):
        result = UltimateAI.parse_datetime(
            "2026-12-24T06:05:11Z"
        )
        self.assertEqual(
            result,
            datetime(2026, 12, 24, 6, 5, 11,
                     tzinfo=timezone.utc)
        )

    def test_naive_datetime_is_treated_as_utc(self):
        result = UltimateAI.parse_datetime(
            "2026-12-24T06:05:11"
        )
        self.assertEqual(
            result,
            datetime(2026, 12, 24, 6, 5, 11,
                     tzinfo=timezone.utc)
        )

    def test_non_utc_offset_is_normalized_to_utc(self):
        result = UltimateAI.parse_datetime(
            "2026-12-24T09:35:11+03:30"
        )
        self.assertEqual(
            result,
            datetime(2026, 12, 24, 6, 5, 11,
                     tzinfo=timezone.utc)
        )

    def test_invalid_datetime_returns_none(self):
        self.assertIsNone(
            UltimateAI.parse_datetime("not-a-date")
        )

    def test_empty_datetime_returns_none(self):
        self.assertIsNone(UltimateAI.parse_datetime(""))

    def test_none_datetime_returns_none(self):
        self.assertIsNone(UltimateAI.parse_datetime(None))

    def test_unrepresentable_datetime_returns_none(self):
        self.assertIsNone(
            UltimateAI.parse_datetime("9999-99-99T99:99:99")
        )


if __name__ == "__main__":
    unittest.main()
