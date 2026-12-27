# بوت تيليغرام 1: كرة القدم والقنوات العربية والفرنسية

بوت بيبعت كل يوم مباريات اليوم بتوقيت الإمارات، مع القنوات العربية والفرنسية:

- الدوري الإنجليزي
- دوري أبطال أوروبا
- الدوري الإسباني
- دوري أبطال آسيا للنخبة

## مصادر البيانات (مجانية)

- **TVEvents.org** المجاني: المباريات مع القناة العربية والفرنسية برقمها بالضبط لكل مباراة (مثل beIN Sports MENA 1 وCanal+ Live 6) لما تكون مدرجة بقوائم البث.
- **football-data.org** بتوكن مجاني: الإنجليزي والإسباني ودوري الأبطال كاملة كبديل.
- **TheSportsDB** بالمفتاح المجاني: دوري أبطال آسيا (3 أحداث كحد أقصى باليوم على المفتاح المجاني)، وبديل للإنجليزي والإسباني ودوري الأبطال إذا ما في توكن football-data.org بنفس الحد.
- إذا رقم القناة مش مدرج لمباراة معينة، البوت بيحط القناة العامة من `channels.json` وبيكتب إنو الرقم غير مؤكد بعد، بدل ما يخمّن رقم.


## التشغيل على GitHub بدون سيرفر (GitHub Actions)

البوت بيشتغل مجانًا على GitHub Actions وبيبعت الرسالة كل يوم 11 الصبح بتوقيت الإمارات، بدون سيرفر وبدون ما يضل شغّال على طول. ملاحظة: بهالطريقة ما في أوامر تفاعلية مثل `/today`، بس الرسالة اليومية، وفيك تشغّله يدويًا بأي وقت من تبويب Actions.

الإعداد مرة وحدة:

1. بالمستودع على GitHub روح على **Settings → Secrets and variables → Actions → New repository secret**.
2. ضيف سرّين:
   - `TELEGRAM_BOT_TOKEN`: توكن البوت من BotFather.
   - `TELEGRAM_CHAT_ID`: رقم حسابك على تيليغرام. حتى تعرفه: ابعت `/start` لبوتك، وبعدين افتح بالمتصفح `https://api.telegram.org/bot<TOKEN>/getUpdates` وحط توكنك محل `<TOKEN>`، ودوّر على `"chat":{"id":...}`.
3. (اختياري) ضيف `FOOTBALL_DATA_TOKEN` إذا عندك توكن football-data.org.
4. روح على تبويب **Actions** بالمستودع، اختار **Daily football message**، وكبّس **Run workflow** للتجربة. إذا وصلتك الرسالة على تيليغرام، كل شي تمام وبيصير يبعت لحاله كل يوم.

لتغيير ساعة الإرسال، عدّل سطر `cron` بملف `.github/workflows/daily.yml` (الساعة بتوقيت UTC، والإمارات UTC+4).

## الإعداد على سيرفر (اختياري)

1. اعمل بوت على **@BotFather** بأمر `/newbot` وانسخ التوكن.
2. (اختياري بس منصوح فيه) سجّل حساب مجاني على football-data.org وانسخ الـ API Token.
3. على سيرفرك:

   ```bash
   cp .env.example .env
   nano .env
   set -a; source .env; set +a
   python3 bot.py
   ```

4. افتح البوت على تيليغرام وابعت `/start`.

## الأوامر

`/today` مباريات اليوم، `/tomorrow` مباريات بكرا، `/start` اشتراك يومي، `/stop` إلغاء.

## تجربة بدون تيليغرام

```bash
COMPETITIONS=PL,CL,PD,AFC python3 bot.py --dry-run
```

## التشغيل الدائم (systemd)

عدّل المسارات في `football-bot.service` وبعدين:

```bash
sudo cp football-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now football-bot
```

التوكنات بتضل بملف `.env` على سيرفرك وما بتنرفع على GitHub. المتطلبات: Python 3.10+ بس.
