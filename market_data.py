
def fetch_gold():

    url = "https://biquote.io/api/XAUUSD/ohlc"

    response = SESSION.get(
        url,
        params={
            "interval": "5m",
            "limit": 288
        },
        timeout=TIMEOUT
    )

    response.raise_for_status()

    data = response.json()

    if not isinstance(data, dict):
        raise ValueError("Invalid XAU/USD API response")

    bars = data.get("bars")

    if not isinstance(bars, list) or not bars:
        raise ValueError("Invalid XAU/USD API response")

    df = pd.DataFrame(bars)

    required = [
        "openTime", "open", "high",
        "low", "close"
    ]

    for col in required:
        if col not in df.columns:
            raise ValueError(f"XAU/USD missing field: {col}")

    # حذف کندل در حال تشکیل
    if "isOpen" in df.columns:
        df = df[df["isOpen"] == False].copy()

    if df.empty:
        raise ValueError("No closed gold candles")

    # تبدیل زمان به میلی‌ثانیه UTC
    timestamps = pd.to_datetime(
        df["openTime"],
        utc=True,
        errors="coerce"
    )

    if timestamps.isna().any():
        raise ValueError("Invalid XAU/USD candle timestamps")

    df["time"] = timestamps.astype("int64") // 1_000_000

    # استفاده از Tick Volume در صورت وجود
    if "tickVolume" in df.columns:
        tick_volume = pd.to_numeric(
            df["tickVolume"],
            errors="coerce"
        )
    else:
        tick_volume = pd.Series(
            0, index=df.index, dtype="float64"
        )

    if "volume" in df.columns:
        normal_volume = pd.to_numeric(
            df["volume"],
            errors="coerce"
        )
    else:
        normal_volume = pd.Series(
            0, index=df.index, dtype="float64"
        )

    df["volume"] = tick_volume.where(
        tick_volume > 0,
        normal_volume
    )

    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

    df = df[
        ["time", "open", "high", "low", "close", "volume"]
    ]

    return validate_data(
        df,
        "XAU/USD",
        INTERVALS["5m"]
    )
