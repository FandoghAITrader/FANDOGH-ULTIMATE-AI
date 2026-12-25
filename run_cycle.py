def build_report(bot, market_results):
    sections = [
        market_summary(
            market,
            market_results.get(market),
            bot
        )
        for market in bot.MARKETS
    ]

    stats = bot.performance.statistics()

    report = (
        "📋 گزارش دوره‌ای ۳۰ دقیقه‌ای فندق آلتیمیت AI\n"
        "🕯 مبنای تحلیل تکنیکال: کندل‌های ۱۵ دقیقه‌ای\n"
        f"🕒 زمان تولید: "
        f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        + "\n\n".join(sections)
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        "📚 خلاصه عملکرد معاملات آزمایشی\n"
        f"🟡 معاملات باز: {stats.get('open_signals', 0)}\n"
        f"📦 معاملات بسته‌شده: {stats.get('closed_signals', 0)}\n"
        f"🏆 نتایج مثبت ثبت‌شده: {stats.get('wins', 0)}\n"
        f"🔻 نتایج منفی ثبت‌شده: {stats.get('losses', 0)}\n"
        f"⚠️ موارد نیازمند بررسی: {stats.get('review_required', 0)}\n\n"
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        + PaperPerformanceReporter.build_report(
            getattr(bot.performance, "records", [])
        )
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        + monitoring_report(bot, market_results)
        + "\n\n━━━━━━━━━━━━━━━━━━\n"
        "امتیازهای تحلیلی احتمال موفقیت نیستند و "
        "نتایج گذشته تضمین‌کننده آینده نیستند.\n"
        "حالت سیستم: PAPER ONLY"
    )

    return report
