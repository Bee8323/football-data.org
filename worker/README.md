# البوت على Cloudflare Workers (أوامر فورية)

هيدي النسخة بترد فورًا على `/today` و`/tomorrow` وبتضل تبعت الرسالة
اليومية 11 الصبح بتوقيت الإمارات. مجانية بالكامل على خطة Cloudflare
المجانية.

## الإعداد (مرة وحدة)

1. اعمل حساب مجاني على https://dash.cloudflare.com
2. من القائمة: **Workers & Pages → Create → Create Worker**، سمّيه
   `football-bot` وكبّس **Deploy**.
3. كبّس **Edit code**، امسح الكود الموجود والصق محتوى `worker.js`
   كامل، وبعدين **Deploy**.
4. روح **Settings → Variables and Secrets** وضيف 3 أسرار (Secret):
   - `TELEGRAM_BOT_TOKEN`: توكن البوت من BotFather.
   - `TELEGRAM_CHAT_ID`: رقم حسابك على تيليغرام.
   - `WEBHOOK_SECRET`: أي نص عشوائي من عندك (حروف وأرقام).
5. روح **Settings → Triggers → Cron Triggers → Add** وحط:
   `0 7 * * *` (يعني 07:00 UTC = 11:00 بتوقيت الإمارات).
6. انسخ رابط الـ Worker (بيكون شكله
   `https://football-bot.<اسمك>.workers.dev`) وافتح بالمتصفح هالرابط
   بعد ما تعبّي القيم:

   ```
   https://api.telegram.org/bot<TOKEN>/setWebhook?url=<WORKER_URL>&secret_token=<WEBHOOK_SECRET>
   ```

   إذا طلع `"ok":true` معناها نجح الربط.
7. جرّب: ابعت لبوتك `/today` وبعدين `/tomorrow`.

## ملاحظات

- بعد تفعيل الـ Worker، الرسالة اليومية بتصير توصلك منه. وقّف تشغيل
  GitHub Actions اليومي (من تبويب Actions اختار الـ workflow وبعدين
  `...` → Disable workflow) حتى ما توصلك الرسالة مرتين، أو خلّيه
  احتياط إذا بتحب.
- لإلغاء الربط: افتح
  `https://api.telegram.org/bot<TOKEN>/deleteWebhook`
