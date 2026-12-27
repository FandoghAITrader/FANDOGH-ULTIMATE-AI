"""Shared signal-quality policy for the FANDOGH paper signal pipeline."""

# Technical confirmation scores, not probabilities of success.
MIN_SIGNAL_SCORE = 65.0
FOUR_HOUR_MIN_SIGNAL_SCORE = 70.0

DAILY_TIMEFRAME_MINIMUM_SCORES = {
    "1h": MIN_SIGNAL_SCORE,
    "4h": FOUR_HOUR_MIN_SIGNAL_SCORE,
}
