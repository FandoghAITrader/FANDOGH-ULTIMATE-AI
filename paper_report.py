from paper_metrics import PaperMetrics


class PaperPerformanceReporter:
    MARKET_NAMES = {
        "BTC/USD": "بیت‌کوین",
        "BTC/USDT": "بیت‌کوین",
        "XAU/USD": "طلای جهانی",
        "XAUUSD": "طلای جهانی",
    }

    @staticmethod
    def format_number(value, suffix=""):
        if value is None:
            return "نامشخص"

        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return "نامشخص"

        return f"{number:+.2f}{suffix}".replace(
            ".", "٫"
        ).translate(
            str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
        )

    @staticmethod
    def format_count(value):
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            number = 0

        return str(number).translate(
            str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
        )

    @classmethod
    def format_section(cls, title, summary):
        if not isinstance(summary, dict):
            summary = {}

        total = summary.get("total_gross_r", 0)
        average = summary.get("average_gross_r")
        factor = summary.get("profit_factor")

        return (
            f"📊 {title}\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📁 معاملات بسته‌شده: "
            f"{cls.format_count(summary.get('closed_signals', 0))}\n"
            f"✅ معاملات محاسبه‌شده: "
            f"{cls.format_count(summary.get('measured_signals', 0))}\n"
            f"⚪ معاملات خارج از محاسبه: "
            f"{cls.format_count(summary.get('excluded_signals', 0))}\n"
            f"📈 مجموع عملکرد: "
            f"{cls.format_number(total, 'R')}\n"
            f"📉 میانگین هر معامله: "
            f"{cls.format_number(average, 'R')}\n"
            f"💹 ضریب سود به زیان: "
            f"{cls.format_number(factor)}\n"
        )

    @classmethod
    def build_report(cls, records):
        if not isinstance(records, (list, tuple)):
            records = []

        overall = PaperMetrics.summarize(records)
        markets = PaperMetrics.summarize_by_market(records)

        sections = [
            "💎 گزارش عملکرد آزمایشی فندق",
            "━━━━━━━━━━━━━━━━━━",
            "🧪 حالت اجرا: PAPER ONLY",
            "",
            cls.format_section("عملکرد کلی", overall),
        ]

        for market in sorted(markets):
            name = cls.MARKET_NAMES.get(market, market)
            sections.extend([
                "",
                cls.format_section(
                    name,
                    markets[market],
                ),
            ])

        sections.extend([
            "",
            "━━━━━━━━━━━━━━━━━━",
            "ℹ️ مدل محاسبه فرض می‌کند حجم معامله "
            "در سه بخش مساوی در TP1، TP2 و TP3 بسته می‌شود.",
            "هزینه کارمزد و لغزش قیمت در محاسبات لحاظ نشده است.",
            "این گزارش فقط شبیه‌سازی تاریخی است و تضمین عملکرد آینده نیست.",
        ])

        return "\n".join(sections)
