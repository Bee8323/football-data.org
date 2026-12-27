#!/usr/bin/env python3
"""تنبيهات أحداث beIN SPORTS اللايف قبل ما تبلش.

يقرأ جدول بث beIN MENA من الـ API اللي بيغذّي صفحة tv-guide،
وبيبعت تنبيه تيليغرام لكل حدث لايف بيبلش خلال نافذة التنبيه.
القنوات العربية بس، بدون قناة الأخبار والنشرات.

التشغيل على GitHub Actions مرة بالساعة بوضع --loop: الشغلة بتضل
صاحية وبتفحص كل دقيقة وبتبعت التنبيه قبل الحدث بحوالي ربع ساعة،
لأنو cron الـ 5 دقائق على GitHub ما بيشتغل فعليًا كل 5 دقائق.
ملف حالة (sent.json) بينحفظ بالـ cache حتى ما يتكرر نفس التنبيه.
"""
import json
import os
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
# نافذة التنبيه: قبل الحدث بـ 10 لـ 20 دقيقة (الهدف ربع ساعة).
# وضع --loop بيفحص كل دقيقة فالنافذة الضيقة ما بتفوّت شي.
WINDOW_MIN = int(os.environ.get("ALERT_WINDOW_MIN", "10"))
WINDOW_MAX = int(os.environ.get("ALERT_WINDOW_MAX", "20"))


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


def upcoming_live_events(now):
    channels = arabic_channels()
    start_after = now - timedelta(minutes=5)
    start_before = now + timedelta(minutes=WINDOW_MAX + 5)
    events = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for result in pool.map(
                lambda c: channel_events(c, start_after, start_before),
                channels):
            events.extend(result)
    lo = now + timedelta(minutes=WINDOW_MIN)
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
    else:
        headline = "🔴 حدث لايف بلّش هلق"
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
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps({"chat_id": chat_id, "text": text}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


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
        else:
            send_telegram(text)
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
    deadline = time.time() + loop_minutes * 60
    while True:
        now = (datetime.fromisoformat(fake_now.replace("Z", "+00:00"))
               if fake_now else datetime.now(timezone.utc))
        sent = check_once(now, dry_run, sent)
        if fake_now or time.time() + 60 > deadline:
            break
        time.sleep(60)


if __name__ == "__main__":
    main()
