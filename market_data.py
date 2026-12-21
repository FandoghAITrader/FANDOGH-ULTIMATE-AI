    # تشخیص خودکار واحد زمان کندل
    raw_time = df["openTime"]

    if pd.api.types.is_numeric_dtype(raw_time):
        numeric_time = pd.to_numeric(raw_time, errors="coerce")
        valid_time = numeric_time.dropna()

        if valid_time.empty:
            raise ValueError("Invalid XAU/USD candle timestamps")

        sample = float(valid_time.iloc[-1])

        if sample >= 1e17:
            timestamps = pd.to_datetime(
                numeric_time, unit="ns", utc=True, errors="coerce"
            )
        elif sample >= 1e14:
            timestamps = pd.to_datetime(
                numeric_time, unit="us", utc=True, errors="coerce"
            )
        elif sample >= 1e11:
            timestamps = pd.to_datetime(
                numeric_time, unit="ms", utc=True, errors="coerce"
            )
        else:
            timestamps = pd.to_datetime(
                numeric_time, unit="s", utc=True, errors="coerce"
            )
    else:
        timestamps = pd.to_datetime(
            raw_time, utc=True, errors="coerce"
        )

    if timestamps.isna().any():
        raise ValueError("Invalid XAU/USD candle timestamps")

    df["time"] = timestamps.astype("int64") // 1_000_000
