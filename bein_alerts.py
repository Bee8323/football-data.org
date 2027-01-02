#!/usr/bin/env python3
"""تنبيهات أحداث beIN SPORTS اللايف قبل ما تبلش.

يقرأ جدول بث beIN من دليل bein.com الرسمي (أحدث من دليل
beinsports.com اللي غلّط بقناة حدث NFL)، وبيبعت تنبيه تيليغرام
لكل حدث لايف بيبلش خلال نافذة التنبيه. القنوات العربية بس،
بدون قناة الأخبار والنشرات. دليل beinsports.com احتياطي بس.

التشغيل على GitHub Actions مرة بالساعة بوضع --loop: الشغلة بتضل
صاحية وبتفحص كل دقيقة وبتبعت التنبيه قبل الحدث بحوالي ربع ساعة،
لأنو cron الـ 5 دقائق على GitHub ما بيشتغل فعليًا كل 5 دقائق.
ملف حالة (sent.json) بينحفظ بالـ cache حتى ما يتكرر نفس التنبيه.
"""
import html
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = "https://www.beinsports.com/api/opta"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; bein-alerts-bot/1.0)"}
TZ = ZoneInfo(os.environ.get("TIMEZONE", "Asia/Dubai"))
STATE_FILE = Path(__file__).resolve().parent / "sent.json"
# نافذة التنبيه: الهدف ربع ساعة قبل الحدث، بس النافذة أوسع
# (3 لـ 20 دقيقة) لأنو تشغيلات GitHub بتتأخر وبتتكدس بالطابور،
# ونافذة ضيقة كانت تفوّت التنبيه كليًا. التنبيه بيذكر الدقائق
# الباقية فعليًا، وملف sent بيمنع التكرار.
WINDOW_MIN = int(os.environ.get("ALERT_WINDOW_MIN", "3"))
WINDOW_MAX = int(os.environ.get("ALERT_WINDOW_MAX", "20"))
# تعويض الفجوات: إذا ما كان في تشغيل شغال بنافذة التنبيه (تشغيل
# تأخر بدايته على GitHub)، الحدث اللي بلّش من أقل من هالمدة
# ولسا ما انبعت تنبيهه بينبعت متأخر بدل ما يضيع كليًا.
CATCHUP_MINUTES = int(os.environ.get("ALERT_CATCHUP_MINUTES", "30"))


def http_get_json(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def arabic_channels():
    """قنوات MENA العربية بس: بدون EN وFR وقناة الأخبار."""
    data = http_get_json(f"{BASE}/tv-channel?region=en-mena")
    channels = []
    for ch in data.get("rows", []):
        name = ch.get("name", "")
        if " EN " in name or name.endswith(" EN") or " FR " in name \
                or name.endswith(" FR") or "NEWS" in name:
            continue
        channels.append(ch)
    return channels


def channel_events(channel, start_after, start_before):
    fmt = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.000")
    url = (f"{BASE}/tv-event?&startBefore={fmt(start_before)}Z"
           f"&endAfter={fmt(start_after)}Z&channelIds={channel['id']}")
    try:
        rows = http_get_json(url).get("rows", [])
    except Exception as exc:
        print(f"Warning: {channel['name']} failed: {exc}", file=sys.stderr)
        return []
    events = []
    for row in rows:
        if not row.get("live"):
            continue
        try:
            start = datetime.fromisoformat(
                row["startDate"].replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        events.append({
            "id": row.get("id") or f"{channel['name']}|{row.get('title')}|{row.get('startDate')}",
            "title": row.get("title", "?"),
            "category": row.get("categoryArabic") or row.get("category", ""),
            "channel": channel["name"],
            "start": start,
        })
    return events


QATAR = ZoneInfo("Asia/Qatar")

# اسم القناة من اسم ملف شعارها بدليل bein.com.
LOGO_CHANNELS = [
    (r"SPORTS_FTA", "beIN SPORTS"),
    (r"4k_DIGITAL", "beIN 4K"),
    (r"SPORTS66", "beIN SPORTS 6"),
    (r"SPORTS_MAX(\d)", r"beIN SPORTS MAX \1"),
    (r"SPORTS_XTRA_?0?(\d)", r"beIN SPORTS XTRA \1"),
    (r"SPORTSXTRA(\d)", r"beIN SPORTS XTRA \1"),
    (r"SPORTS(\d)_DIGITAL", r"beIN SPORTS \1"),
    (r"beINSPORTS(\d)\.png", r"beIN SPORTS \1"),
]


def channel_from_logo(url):
    name = url.rsplit("/", 1)[-1]
    if any(x in name for x in ("ENGLISH", "FRENCH", "NEWS", "Alkass")):
        return None
    for pattern, repl in LOGO_CHANNELS:
        m = re.search(pattern, name)
        if m:
            return m.expand(repl) if "\\" in repl else repl
    return None


def bein_com_events(now):
    """أحداث لايف من دليل bein.com الرسمي (توقيت قطر)."""
    events = []
    for offset in (0, 1):
        day = now.astimezone(QATAR).date() + timedelta(days=offset)
        url = ("https://www.bein.com/en/epg-ajax-template/?action=epg_fetch"
               f"&category=sports&cdate={day.isoformat()}&language=EN"
               "&loadindex=0&mins=00&offset=0&postid=25356"
               "&serviceidentity=bein.net")
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=30) as resp:
            page = resp.read().decode("utf-8", "ignore")
        for m in re.finditer(
                r"<li live='1'[^>]*data-img='([^']*)'[^>]*"
                r"category='([^']*)'[^>]*>(.*?)</li>", page, re.S):
            channel = channel_from_logo(m.group(1))
            if not channel:
                continue
            title_m = re.search(r"class=title>([^<]*)", m.group(3))
            prog = re.search(r"data-start='([^']*)'", m.group(3))
            if not title_m or not prog:
                continue
            try:
                start = datetime.strptime(
                    prog.group(1), "%Y-%m-%d %H:%M:%S").replace(
                        tzinfo=QATAR).astimezone(timezone.utc)
            except ValueError:
                continue
            title = html.unescape(title_m.group(1)).strip()
            events.append({
                "id": f"bein.com|{channel}|{title}|{prog.group(1)}",
                "title": title,
                "category": html.unescape(m.group(2)).strip(),
                "channel": channel,
                "start": start,
            })
    return events


def upcoming_live_events(now):
    try:
        events = bein_com_events(now)
    except Exception as exc:
        print(f"Warning: bein.com guide failed: {exc}", file=sys.stderr)
        events = []
    if not events:
        channels = arabic_channels()
        start_after = now - timedelta(minutes=CATCHUP_MINUTES + 5)
        start_before = now + timedelta(minutes=WINDOW_MAX + 5)
        with ThreadPoolExecutor(max_workers=8) as pool:
            for result in pool.map(
                    lambda c: channel_events(c, start_after, start_before),
                    channels):
                events.extend(result)
    lo = now - timedelta(minutes=CATCHUP_MINUTES)
    hi = now + timedelta(minutes=WINDOW_MAX)
    due = [e for e in events if lo <= e["start"] <= hi]
    # نفس الحدث على أكتر من قناة = تنبيه واحد بيجمع القنوات.
    grouped = {}
    for e in due:
        # نفس المباراة ممكن عنوانها يختلف شوي بين القنوات
        # (متل إضافة Week 17)، فمنجمع على أسماء الفريقين بس.
        key = (e["title"].split(" - ")[0].lower(), e["start"])
        grouped.setdefault(key, {**e, "channels": []})
        if e["channel"] not in grouped[key]["channels"]:
            grouped[key]["channels"].append(e["channel"])
        grouped[key].setdefault("ids", []).append(e["id"])
    return sorted(grouped.values(), key=lambda e: e["start"])


def _norm(name):
    return " ".join(name.lower().replace(".", " ").replace("-", " ").split())


def kickoff_lookup(now):
    """ساعات ضربات البداية من TVEvents للمقارنة مع بداية بث beIN."""
    lookup = []
    base_day = now.astimezone(TZ).date()
    for offset in (-1, 0, 1):
        day = base_day + timedelta(days=offset)
        url = ("https://tvevents.org/api/v1/matches?sport=soccer"
               f"&date={day.isoformat()}&limit=1000")
        try:
            data = http_get_json(url)
        except Exception:
            continue
        for match in data.get("matches", []) or []:
            try:
                kickoff = datetime.fromisoformat(
                    match["kickoff_utc"].replace("Z", "+00:00"))
            except (KeyError, ValueError):
                continue
            lookup.append((_norm(match.get("home_team", "")),
                           _norm(match.get("away_team", "")), kickoff))
    return lookup


def find_kickoff(title, lookup):
    """طابِق عنوان حدث beIN مع مباراة معروفة وارجع ساعة بدايتها."""
    head = title.split(" - ")[0]
    for sep in (" vs ", " @ ", " v "):
        if sep in head:
            home, away = (_norm(p) for p in head.split(sep, 1))
            break
    else:
        return None
    # شيل لاحقات متل (KSA) و FC من أسماء beIN للمقارنة.
    clean = lambda n: " ".join(
        w for w in n.split() if w not in ("fc", "club") and not w.startswith("("))
    home, away = clean(home), clean(away)
    for h, a, kickoff in lookup:
        if (home in clean(h) or clean(h) in home) and \
                (away in clean(a) or clean(a) in away):
            return kickoff
    return None


def load_sent():
    try:
        return set(json.loads(STATE_FILE.read_text()))
    except Exception:
        return set()


def save_sent(sent):
    STATE_FILE.write_text(json.dumps(sorted(sent)[-500:]))


def format_alert(event, now=None):
    start_local = event["start"].astimezone(TZ)
    mins = None
    if now is not None:
        mins = round((event["start"] - now).total_seconds() / 60)
    if mins is None:
        headline = "🔴 حدث لايف قريب"
    elif mins > 2:
        headline = f"🔴 حدث لايف بيبلش بعد {mins} دقيقة تقريبًا"
    elif mins >= -2:
        headline = "🔴 حدث لايف بلّش هلق"
    else:
        headline = f"🔴 حدث لايف بلّش من {-mins} دقيقة"
    lines = [
        headline,
        "",
        f"🏆 {event['title']}",
    ]
    if event["category"]:
        lines.append(f"📌 {event['category']}")
    kickoff = event.get("kickoff")
    if kickoff:
        kick_local = kickoff.astimezone(TZ)
        studio_min = int((kickoff - event["start"]).total_seconds() // 60)
        if studio_min >= 10:
            lines.append(
                f"🎙 الاستوديو بيبلش {start_local.strftime('%H:%M')} "
                f"والمباراة {kick_local.strftime('%H:%M')} بتوقيت الإمارات")
        else:
            lines.append(
                f"🕐 المباراة {kick_local.strftime('%H:%M')} بتوقيت الإمارات")
    else:
        lines.append(f"🕐 {start_local.strftime('%H:%M')} بتوقيت الإمارات")
    lines.append(f"📺 {'، '.join(sorted(event['channels']))}")
    return "\n".join(lines)


def send_telegram(text):
    # بوت منفصل للتنبيهات، حتى يقدر يوقف أي بوت لحاله.
    token = os.environ.get("BEIN_TELEGRAM_BOT_TOKEN") or os.environ["TELEGRAM_BOT_TOKEN"]
    # Alerts go to Farah only, not the group: BEIN_TELEGRAM_CHAT_ID
    # holds his own id, while TELEGRAM_CHAT_ID (him plus group) is
    # only a fallback until that secret is set.
    raw = (os.environ.get("BEIN_TELEGRAM_CHAT_ID", "").strip()
           or os.environ["TELEGRAM_CHAT_ID"])
    chat_ids = [c.strip() for c in raw.split(",") if c.strip()]
    delivered = False
    for chat_id in chat_ids:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=json.dumps({"chat_id": chat_id, "text": text}).encode(),
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp.read()
            delivered = True
        except Exception as exc:
            # One bad recipient (e.g. bot not in the group yet) must
            # not kill the alert loop for everyone else.
            print(f"Warning: send to {chat_id} failed: {exc}",
                  file=sys.stderr, flush=True)
    return delivered


def check_once(now, dry_run, sent):
    events = upcoming_live_events(now)
    if events:
        lookup = kickoff_lookup(now)
        for event in events:
            event["kickoff"] = find_kickoff(event["title"], lookup)
    new = [e for e in events if not any(i in sent for i in e["ids"])]
    print(f"{now.isoformat()} {len(events)} live event(s) in window, "
          f"{len(new)} new alert(s).", flush=True)
    for event in new:
        text = format_alert(event, now)
        if dry_run:
            print("---\n" + text, flush=True)
            delivered = True
        else:
            delivered = send_telegram(text)
        if not delivered:
            # Do not mark as sent: retry on the next check while
            # the event is still inside the alert window.
            continue
        sent.update(event["ids"])
        if not dry_run:
            save_sent(sent)
    return sent


def main():
    dry_run = "--dry-run" in sys.argv
    fake_now = os.environ.get("FAKE_NOW")
    loop_minutes = 0
    if "--loop" in sys.argv:
        idx = sys.argv.index("--loop")
        loop_minutes = int(sys.argv[idx + 1]) if idx + 1 < len(sys.argv) else 70
    sent = load_sent()
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch" \
            and not dry_run:
        # Manual run = send one test message so delivery to Farah
        # can be verified without waiting for a live event.
        print("Manual run: sending test message.", flush=True)
        send_telegram("✅ رسالة اختبار من بوت تنبيهات beIN")
    deadline = time.time() + loop_minutes * 60
    while True:
        now = (datetime.fromisoformat(fake_now.replace("Z", "+00:00"))
               if fake_now else datetime.now(timezone.utc))
        try:
            sent = check_once(now, dry_run, sent)
        except Exception as exc:
            print(f"Warning: check failed: {exc}", file=sys.stderr, flush=True)
        if fake_now or time.time() + 60 > deadline:
            break
        time.sleep(60)


if __name__ == "__main__":
    main()
