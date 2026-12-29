from paper_metrics import PaperMetrics


class PaperPerformanceReporter:
    MARKET_NAMES = {
        "BTC/USD": "بیت‌کوین",
        "BTC/USDT": "بیت‌کوین",
        "XAU/USD": "قرارداد دائمی طلا (XAU-SWAP-USDT)",
        "XAUUSD": "XAUUSD (نماد قدیمی)",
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
        drawdown = summary.get("max_drawdown_r")
        win_rate = summary.get("win_rate_percent")

        if summary.get("costs_included"):
            net_section = (
                f"🧾 عملکرد خالص برآوردی: "
                f"{cls.format_number(summary.get('total_net_r'), 'R')}\n"
                f"💵 سود/زیان خالص برآوردی: "
                f"{cls.format_number(summary.get('total_net_pnl'), ' USDT')}\n"
                f"📉 میانگین خالص هر معامله: "
                f"{cls.format_number(summary.get('average_net_r'), 'R')}\n"
                f"💳 کارمزد برآوردی: "
                f"{cls.format_number(summary.get('total_fees'), ' USDT')}\n"
                f"↔️ هزینه لغزش برآوردی: "
                f"{cls.format_number(summary.get('total_estimated_slippage_cost'), ' USDT')}\n"
                f"معاملات دارای مدل هزینه: "
                f"{cls.format_count(summary.get('net_measured_signals', 0))}\n"
                f"معاملات فاقد مدل هزینه: "
                f"{cls.format_count(summary.get('net_excluded_signals', 0))}\n"
            )
        else:
            net_section = (
                "🧾 عملکرد خالص: محاسبه نشده؛ "
                "مدل هزینه صریح و حجم معتبر برای معاملات در دسترس نیست.\n"
            )

        return (
            f"📊 {title}\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📁 معاملات بسته‌شده: "
            f"{cls.format_count(summary.get('closed_signals', 0))}\n"
            f"✅ معاملات محاسبه‌شده: "
            f"{cls.format_count(summary.get('measured_signals', 0))}\n"
            f"⚪ معاملات خارج از محاسبه: "
            f"{cls.format_count(summary.get('excluded_signals', 0))}\n"
            f"📈 مجموع عملکرد ناخالص: "
            f"{cls.format_number(total, 'R')}\n"
            f"📉 میانگین عملکرد ناخالص: "
            f"{cls.format_number(average, 'R')}\n"
            f"💹 ضریب سود به زیان ناخالص: "
            f"{cls.format_number(factor)}\n"
            f"📉 حداکثر افت سرمایه: "
            f"{cls.format_number(drawdown, 'R')}\n"
            f"🎯 نرخ برد: "
            f"{cls.format_number(win_rate, '%')}\n"
            f"{net_section}"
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
            "ℹ️ مدل محاسبه ناخالص فرض می‌کند حجم معامله "
            "بر پایهٔ مدل سه بخش مساوی در TP1، TP2 و TP3 است؛ برای رعایت گام حجم قرارداد، دو بخش نخست هم‌اندازه‌اند و باقیماندهٔ گردکردن به بخش سوم می‌رسد.",
            "خالص فقط برای معاملاتی محاسبه می‌شود که مدل صریح کارمزد و لغزش قیمت، "
            "لغزش قیمت و اندازه پوزیشن صریح و معتبر دارند.",
            "اعداد خالص برآوردی‌اند و قیمت اجرای واقعی یا تضمین سود نیستند.",
            "این گزارش فقط شبیه‌سازی تاریخی است و تضمین عملکرد آینده نیست.",
        ])

        return "\n".join(sections)
