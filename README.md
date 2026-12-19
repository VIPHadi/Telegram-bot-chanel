# بوت إدارة الكلايش ودلائل الثقة (تلغرام + GitHub Actions)

## طريقة الرفع والتشغيل السريع على GitHub
1. فك ضغط الملف وادخل إلى مجلد `telegram_bot` ثم ارفع جميع الملفات بداخله إلى مستودع GitHub (تأكد أن مجلد `.github/workflows/run_bot.yml` مرفوع بنفس المسار).
2. اذهب إلى **Settings → Secrets and variables → Actions** وأضف الأسرار التالية:
   - `BOT_TOKEN`: توكن البوت من `@BotFather`
   - `ADMIN_ID`: الآيدي الرقمي لحساب المالك من `@userinfobot`
   - `CHANNEL_ID`: يوزر القناة مثل `@mychannel` أو الآيدي الرقمي لها
3. اذهب إلى **Settings → Actions → General → Workflow permissions** واختر **Read and write permissions** ثم اضغط **Save**.
4. افتح تبويب **Actions** → اختر **Run Telegram Bot Forever** → اضغط **Run workflow**.

## الرموز المتاحة داخل نص الثقة الافتراضي
- `{num}`: رقم دليل الثقة التلقائي (`1`, `2`, `3`...)
- `{by}`: اسم المالك أو الأدمن الذي نشر الصورة (اختياري)

مثال: `✅ إثبات ثقة رقم #{num} | بواسطة: {by}`
