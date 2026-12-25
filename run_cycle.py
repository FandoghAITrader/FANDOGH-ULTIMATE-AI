report = (
    "📋 گزارش دوره‌ای ۳۰ دقیقه‌ای فندق آلتیمیت AI\n"
    "🕯 مبنای تحلیل تکنیکال: کندل‌های ۱۵ دقیقه‌ای\n"    # ← این خط
    f"🕒 زمان تولید: "
    f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
    "━━━━━━━━━━━━━━━━━━\n\n"
    + "\n\n".join(sections)
    ...
)
