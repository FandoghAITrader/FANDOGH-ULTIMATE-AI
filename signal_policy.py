"""Shared signal-quality policy for the FANDOGH paper signal pipeline."""

# Technical confirmation scores, not probabilities of success.
# Technical confirmation scores, not probabilities of success.
MIN_SIGNAL_SCORE = 65.0
FOUR_HOUR_MIN_SIGNAL_SCORE = 70.0

# 1h can proceed with one valid 1h/4h directional context because its
# 15m entry and 5m trigger remain mandatory. 4h keeps both contexts.
ONE_HOUR_MIN_VALID_TIMEFRAMES = 1
FOUR_HOUR_MIN_VALID_TIMEFRAMES = 2

DAILY_TIMEFRAME_MINIMUM_SCORES = {
    "1h": MIN_SIGNAL_SCORE,
    "4h": FOUR_HOUR_MIN_SIGNAL_SCORE,
}
