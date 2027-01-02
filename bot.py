#!/usr/bin/env python3
"""
Telegram bot: daily sports events with start times (UAE time by default)
and Arab / French broadcast channels.

Free data sources, combined:
  - football-data.org (free token): Premier League, La Liga, Champions
    League in full. Optional but recommended.
  - TheSportsDB free key, queried per competition: Saudi Pro League, AFC
    Champions League Elite, WWE, UFC, Boxing, and rugby (Top 14, Six
    Nations, European Champions Cup, English Premiership). The free key
    returns at most 3 events per competition per day, so busy days may be
    incomplete. Without a football-data.org token it is also used for the
    Premier League, La Liga, and Champions League (same 3-event cap).

Channels come from channels.json (competition -> {"arab": [...],
"french": [...]}), set once for your region. The bot never guesses.

Environment variables:
    TELEGRAM_BOT_TOKEN   Token from @BotFather (required to run the bot)
    FOOTBALL_DATA_TOKEN  Free token from football-data.org (optional)
    THESPORTSDB_API_KEY  TheSportsDB key (default: free key 123)
    TIMEZONE             IANA timezone (default Asia/Dubai)
    SEND_TIME            Daily send time HH:MM in TIMEZONE (default 09:00)
    TELEGRAM_CHAT_ID     Optional fixed chat to always send the daily list to

Usage:
    python3 bot.py              # run the bot (long polling + daily send)
    python3 bot.py --dry-run    # print today's message and exit (no Telegram)
    python3 bot.py --dry-run --tomorrow
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent
SUBSCRIBERS_FILE = BASE_DIR / "subscribers.json"
CHANNELS_FILE = BASE_DIR / "channels.json"
USER_AGENT = "telegram-matches-bot/2.0 (personal use)"

# key -> (Arabic name, football-data.org code or None, TheSportsDB league id)
COMPETITIONS = {
    "PL": ("الدوري الإنجليزي", "PL", 4328),
    "PD": ("الدوري الإسباني", "PD", 4335),
    "CL": ("دوري أبطال أوروبا", "CL", 4480),
    "SAUDI": ("الدوري السعودي", None, 4668),
    "AFC": ("دوري أبطال آسيا للنخبة", None, 4719),
    "WWE": ("WWE", None, 4444),
    "UFC": ("UFC", None, 4443),
    "BOXING": ("بوكسينغ", None, 4445),
    "TOP14": ("ركبي - الدوري الفرنسي Top 14", None, 4430),
    "SIXNATIONS": ("ركبي - بطولة الأمم الستة", None, 4714),
    "EUROPEAN_RUGBY": ("ركبي - كأس أبطال أوروبا", None, 4550),
    "PREM_RUGBY": ("ركبي - الدوري الإنجليزي", None, 4414),
}


def selected_competitions() -> list[str]:
    """Competition keys from the COMPETITIONS env var, or all of them."""
    raw = os.environ.get("COMPETITIONS", "").strip()
    if not raw:
        return list(COMPETITIONS)
    keys = [k.strip().upper() for k in raw.split(",") if k.strip()]
    return [k for k in keys if k in COMPETITIONS] or list(COMPETITIONS)


def http_get_json(url: str, headers: dict | None = None, timeout: int = 20) -> dict:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def load_channels() -> dict:
    try:
        data = json.loads(CHANNELS_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    channels = {}
    for key, value in data.items():
        if key.startswith("_"):
            continue
        if isinstance(value, dict):
            channels[key.upper()] = {
                "arab": [str(c) for c in value.get("arab", [])],
                "french": [str(c) for c in value.get("french", [])],
            }
        elif isinstance(value, list):  # old flat format
            channels[key.upper()] = {"arab": [str(c) for c in value], "french": []}
    return channels


def in_viewing_day(start: datetime, target: date) -> bool:
    """A viewing day runs 06:00 to 06:00 next morning (UAE time).

    Late European kickoffs fall after midnight in the UAE (e.g. 00:15).
    With a calendar-day boundary they would miss the previous evening's
    daily message and already be finished by the next one, so they
    belong to the evening before.
    """
    day_start = datetime(target.year, target.month, target.day,
                         6, 0, tzinfo=start.tzinfo)
    return day_start <= start < day_start + timedelta(days=1)


def fetch_football_data(target: date, tz: ZoneInfo) -> list[dict]:
    """Premier League / La Liga / Champions League from football-data.org."""
    token = os.environ.get("FOOTBALL_DATA_TOKEN", "").strip()
    if not token:
        return []
    params = urllib.parse.urlencode({
        "dateFrom": (target - timedelta(days=1)).isoformat(),
        "dateTo": (target + timedelta(days=2)).isoformat(),
    })
    data = http_get_json(f"https://api.football-data.org/v4/matches?{params}",
                         headers={"X-Auth-Token": token})
    selected = selected_competitions()
    code_to_key = {code: key for key, (_, code, _) in COMPETITIONS.items()
                   if code and key in selected}
    events = []
    for match in data.get("matches", []) or []:
        code = (match.get("competition") or {}).get("code", "")
        if code not in code_to_key:
            continue
        try:
            start = datetime.fromisoformat(
                match["utcDate"].replace("Z", "+00:00")).astimezone(tz)
        except (KeyError, ValueError):
            continue
        if not in_viewing_day(start, target):
            continue
        home = (match.get("homeTeam") or {}).get("name", "?")
        away = (match.get("awayTeam") or {}).get("name", "?")
        events.append({"key": code_to_key[code], "title": f"{home} × {away}",
                       "start": start})
    return events


def fetch_thesportsdb(target: date, tz: ZoneInfo, keys: list[str]) -> list[dict]:
    """Events per competition from TheSportsDB (free key: max 3 per day)."""
    api_key = os.environ.get("THESPORTSDB_API_KEY", "123").strip() or "123"
    events = []
    for key in keys:
        league_id = COMPETITIONS[key][2]
        # TheSportsDB dates/times are UTC; check neighbouring days, filter locally.
        for offset in (-1, 0, 1):
            day = target + timedelta(days=offset)
            url = (f"https://www.thesportsdb.com/api/v1/json/{api_key}/"
                   f"eventsday.php?d={day.isoformat()}&l={league_id}")
            try:
                data = http_get_json(url)
            except Exception as exc:
                print(f"Warning: TheSportsDB {key} {day} failed: {exc}",
                      file=sys.stderr)
                continue
            for event in data.get("events", []) or []:
                stamp = event.get("strTimestamp") or ""
                try:
                    start = datetime.fromisoformat(stamp).replace(
                        tzinfo=timezone.utc).astimezone(tz)
                except ValueError:
                    continue
                approx = False
                if key in ("UFC", "WWE", "BOXING") and (
                        event.get("strTime") or "") in ("00:00:00", "00:00", ""):
                    # TheSportsDB sometimes gives these cards a date with
                    # no time. Their main cards start 20:00 US Eastern,
                    # which lands after midnight in the UAE. Boxing main
                    # bouts run later in the card, hence approximate.
                    try:
                        event_date = date.fromisoformat(
                            event.get("dateEvent") or "")
                    except ValueError:
                        continue
                    hour = 20
                    approx = key == "BOXING"
                    start = datetime(
                        event_date.year, event_date.month, event_date.day,
                        hour, 0, tzinfo=ZoneInfo("America/New_York")
                    ).astimezone(tz)
                if not in_viewing_day(start, target):
                    continue
                title = (event.get("strEvent") or "").replace(" vs ", " × ")
                if key in ("UFC", "WWE", "BOXING"):
                    # Keep the full event name, e.g.
                    # "UFC Fight Night 296: Rodríguez × Garcia".
                    parts = title.split(" × ", 1)
                    if len(parts) == 2 and ":" not in parts[0]:
                        head = parts[0].rsplit(" ", 1)
                        # Only when the title starts with an event name
                        # (UFC 336 Van, Prime Video Boxing 17 Nasukawa),
                        # not when it is just the two fighters.
                        if len(head) == 2 and any(
                                word in head[0] for word in (
                                    "UFC", "WWE", "Boxing", "Fight Night")):
                            title = f"{head[0]}: {head[1]} × {parts[1]}"
                if key in ("UFC", "WWE", "BOXING") and " × " not in title:
                    # Weekly WWE shows and some boxing cards are listed
                    # without the main bout; say so instead of guessing.
                    title += " — النزال الرئيسي غير معلن بالمصدر بعد"
                if approx:
                    title += " (الساعة تقريبية)"
                events.append({"key": key, "title": title, "start": start,
                               "id": event.get("idEvent")})
    # Deduplicate the same event seen on neighbouring-day queries.
    unique = {}
    for event in events:
        unique[event.get("id") or (event["key"], event["title"], event["start"])] = event
    return list(unique.values())


TVEVENTS_LEAGUES = {
    "English Premier League": "PL",
    "Spanish La Liga": "PD",
    "Spanish LaLiga": "PD",
    "UEFA Champions League": "CL",
    "AFC Champions League": "AFC",
    "AFC Champions League Elite": "AFC",
}


def exact_channels(tv_channels: list[str]) -> dict:
    """Exact Arab (MENA) and French channels for one match, from TVEvents."""
    arab, french = [], []
    for channel in tv_channels or []:
        if channel.endswith("(Ara)"):
            name = channel.replace(" (Ara)", "").strip()
            # Only the numbered Arabic beIN channel, e.g. "beIN Sport 1".
            # No TOD, no beIN Connect, no English-language channel, and
            # no MAX channel (MAX 2 is not beIN Sport 2).
            parts = name.split()
            if parts[:3] == ["beIN", "Sports", "MENA"] and \
                    len(parts) == 4 and parts[3].isdigit():
                name = "beIN Sport " + parts[3]
                if name not in arab:
                    arab.append(name)
        elif channel.endswith("(Fra)"):
            name = channel.replace(" (Fra)", "").strip()
            if name not in french:
                french.append(name)
    french.sort(key=lambda c: (0 if "Live" in c else 1, c))
    return {"arab": arab, "french": french}


def fetch_tvevents(target: date, tz: ZoneInfo, selected: list[str]) -> list[dict]:
    """Fixtures with exact per-match Arab/French channels (free TVEvents API)."""
    events = []
    seen = set()
    for offset in (-1, 0, 1):
        day = target + timedelta(days=offset)
        url = ("https://tvevents.org/api/v1/matches?sport=soccer"
               f"&date={day.isoformat()}&limit=1000")
        try:
            data = http_get_json(url)
        except Exception as exc:
            print(f"Warning: TVEvents {day} failed: {exc}", file=sys.stderr)
            continue
        for match in data.get("matches", []) or []:
            key = TVEVENTS_LEAGUES.get(match.get("league") or "")
            if not key or key not in selected or match.get("id") in seen:
                continue
            try:
                start = datetime.fromisoformat(
                    match["kickoff_utc"].replace("Z", "+00:00")).astimezone(tz)
            except (KeyError, ValueError):
                continue
            if not in_viewing_day(start, target):
                continue
            seen.add(match.get("id"))
            events.append({
                "key": key,
                "title": f"{match.get('home_team', '?')} × {match.get('away_team', '?')}",
                "start": start,
                "channels": exact_channels(match.get("tv_channels") or []),
                "exact": True,
            })
    return events


BEIN_BASE = "https://www.beinsports.com/api/opta"

def _team_tokens(name: str) -> set[str]:
    cleaned = name.lower().replace("-", " ").replace(".", " ")
    drop = {"al", "fc", "club", "riyadh", "ksa", "uae"}
    return {w.strip("()") for w in cleaned.split()
            if w.strip("()") and w.strip("()") not in drop}

def bein_exact_arab_channels(events: list[dict], target: date,
                             tz: ZoneInfo) -> None:
    """Fill missing exact Arab channels from beIN's own TV guide.

    TVEvents sometimes has no Arab listing (e.g. AFC matches). beIN's
    guide lists the exact numbered channel, so match live programmes
    by team names and use that channel instead of the generic fallback.
    """
    missing = [e for e in events if not e.get("channels", {}).get("arab")]
    if not missing:
        return
    headers = {"User-Agent": "Mozilla/5.0 (compatible; football-bot/1.0)"}
    try:
        data = http_get_json(f"{BEIN_BASE}/tv-channel?region=en-mena",
                             headers=headers)
    except Exception as exc:
        print(f"Warning: beIN channels failed: {exc}", file=sys.stderr)
        return
    channels = [c for c in data.get("rows", [])
                if " EN " not in c.get("name", "")
                and not c.get("name", "").endswith(" EN")
                and " FR " not in c.get("name", "")
                and not c.get("name", "").endswith(" FR")
                and "NEWS" not in c.get("name", "")]
    day_start = datetime(target.year, target.month, target.day, tzinfo=tz)
    start_after = (day_start - timedelta(hours=2)).astimezone(timezone.utc)
    start_before = (day_start + timedelta(days=1)).astimezone(timezone.utc)
    fmt = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.000")

    def channel_events(channel):
        url = (f"{BEIN_BASE}/tv-event?&startBefore={fmt(start_before)}Z"
               f"&endAfter={fmt(start_after)}Z&channelIds={channel['id']}")
        try:
            rows = http_get_json(url, headers=headers).get("rows", [])
        except Exception:
            return []
        return [(channel["name"], r.get("title", ""))
                for r in rows if r.get("live")]

    programmes = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for result in pool.map(channel_events, channels):
            programmes.extend(result)
    for event in missing:
        parts = event["title"].split(" × ")
        if len(parts) != 2:
            continue
        home, away = (_team_tokens(parts[0]), _team_tokens(parts[1]))
        found = []
        for channel_name, title in programmes:
            head = title.split(" - ")[0]
            for sep in (" vs ", " @ ", " v "):
                if sep in head:
                    b_home, b_away = (_team_tokens(x)
                                       for x in head.split(sep, 1))
                    break
            else:
                continue
            if home & b_home and away & b_away:
                name = channel_name.strip()
                if name.startswith("beIN SPORTS ") and \
                        name.rsplit(" ", 1)[-1].isdigit():
                    name = "beIN Sport " + name.rsplit(" ", 1)[-1]
                if name not in found:
                    found.append(name)
        if found:
            event.setdefault("channels",
                             {"arab": [], "french": []})["arab"] = sorted(found)
            event["bein_arab_exact"] = True


def fetch_events(target: date, tz: ZoneInfo) -> list[dict]:
    events = []
    selected = selected_competitions()
    # Exact per-match channels first; other sources fill competitions
    # TVEvents has nothing for that day.
    tvevents = fetch_tvevents(target, tz, selected)
    events.extend(tvevents)
    tvevents_covered = {e["key"] for e in tvevents}
    remaining = [k for k in selected if k not in tvevents_covered]
    football_keys = [k for k in remaining if COMPETITIONS[k][1]]
    try:
        football_events = fetch_football_data(target, tz)
    except Exception as exc:
        print(f"Warning: football-data.org failed: {exc}", file=sys.stderr)
        football_events = []
    events.extend(football_events)
    # Competitions football-data.org does not cover, plus fallback for the
    # football ones when no token is configured (or the fetch failed).
    covered = {e["key"] for e in football_events}
    thesportsdb_keys = [k for k in remaining if k not in football_keys]
    if not os.environ.get("FOOTBALL_DATA_TOKEN", "").strip():
        thesportsdb_keys += football_keys
    elif not football_events:
        thesportsdb_keys += [k for k in football_keys if k not in covered]
    events.extend(fetch_thesportsdb(target, tz, thesportsdb_keys))

    if "BOXING" in selected:
        # Fill boxing cards TheSportsDB misses from the box.live feed,
        # so the bout shows on its day with fighters' names.
        known = " ".join(e["title"].lower() for e in events
                         if e["key"] == "BOXING")
        for day, name in upcoming_boxing(target, limit=50):
            if day != target:
                continue
            surnames = [p.strip().split()[-1].lower()
                        for p in name.split(" × ")]
            if surnames and any(s in known for s in surnames):
                continue
            start = datetime(day.year, day.month, day.day, 20, 0,
                             tzinfo=ZoneInfo("America/New_York")
                             ).astimezone(tz)
            events.append({"key": "BOXING",
                           "title": name + " (الساعة تقريبية)",
                           "start": start})

    bein_exact_arab_channels(events, target, tz)
    channels_map = load_channels()
    for event in events:
        event["league"] = COMPETITIONS[event["key"]][0]
        fallback = channels_map.get(event["key"], {"arab": [], "french": []})
        channels = event.get("channels") or {"arab": [], "french": []}
        # Exact channel when the source lists one; otherwise the configured
        # fallback, flagged so the message can say the number is unconfirmed.
        event["arab_exact"] = bool(channels["arab"])
        event["french_exact"] = bool(channels["french"])
        if not channels["arab"]:
            channels["arab"] = fallback["arab"]
        if event["key"] == "AFC":
            channels["french"] = []  # no French broadcaster for AFC
        elif not channels["french"]:
            channels["french"] = fallback["french"]
        event["channels"] = channels
    order = {key: i for i, key in enumerate(COMPETITIONS)}
    return sorted(events, key=lambda e: (order[e["key"]], e["start"]))


def format_message(events: list[dict], target: date, tz_name: str) -> str:
    header = f"🏟 أحداث {target.strftime('%Y-%m-%d')} (بتوقيت {tz_name})"
    if not events:
        return header + "\n\nما في أحداث مجدولة اليوم بالبطولات المتابَعة."
    lines = [header, ""]
    current = None
    for event in events:
        if event["league"] != current:
            current = event["league"]
            if lines[-1] != "":
                lines.append("")
            lines.append(f"🏆 {current}")
            lines.append("")
        elif lines[-1] != "":
            lines.append("")
        when = event["start"].strftime("%H:%M")
        if event["start"].date() != target:
            when = event["start"].strftime("%d/%m %H:%M") + " (بعد نص الليل)"
        lines.append(f"🕐 {when} | {event['title']}")
        arab = "، ".join(event["channels"]["arab"]) or "غير مضبوطة بعد"
        french = "، ".join(event["channels"]["french"]) or "غير مضبوطة بعد"
        if arab != "غير مضبوطة بعد" and not event.get("arab_exact"):
            arab += " (رقم القناة غير مؤكد بعد)"
        if french != "غير مضبوطة بعد" and not event.get("french_exact"):
            french += " (رقم القناة غير مؤكد بعد)"
        if os.environ.get("PLATFORMS_ONLY") == "1":
            platforms = "، ".join(
                event["channels"]["arab"] + event["channels"]["french"])
            lines.append(f"📺 المنصات والقنوات الناقلة: {platforms or 'غير مضبوطة بعد'}")
        else:
            lines.append(f"📺 عربي: {arab}")
            if event["channels"]["french"]:
                lines.append(f"📺 فرنسي: {french}")
    lines.append("")
    lines.append("ملاحظة: القناة برقمها من قوائم البث اليومية لما تكون متوفرة، والمصدر المجاني ممكن ما يجيب كل أحداث اليوم، "
                 "والقنوات حسب إعدادات channels.json.")
    return "\n".join(lines)


def upcoming_boxing(target: date, limit: int = 6) -> list[tuple[date, str]]:
    """Next boxing main bouts (date + fighters) from the box.live feed.

    TheSportsDB misses many cards; this feed lists date and main bout
    for the big cards. No start time, so date only.
    """
    import re as _re
    url = "https://box.live/external-feeds/seconds-out-schedule-0619/"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=20) as response:
            page = response.read().decode("utf-8", "ignore")
    except Exception as exc:
        print(f"Warning: boxing schedule failed: {exc}", file=sys.stderr)
        return []
    out = []
    parts = _re.split(r"<h3[^>]*>(.*?)</h3>", page)
    for i in range(1, len(parts) - 1, 2):
        label = _re.sub(r"<[^>]+>", "", parts[i]).strip()
        label = _re.sub(r"(\d+)(st|nd|rd|th)", r"\1", label)
        try:
            day = datetime.strptime(label, "%A %d %B %Y").date()
        except ValueError:
            continue
        if day < target:
            continue
        for bout in _re.findall(r"<h4[^>]*>(.*?)</h4>", parts[i + 1], _re.S):
            name = _re.sub(r"\s+", " ",
                           _re.sub(r"<[^>]+>", "", bout)).strip()
            name = name.replace(" vs ", " × ")
            if name:
                out.append((day, name))
    return out[:limit]


def daily_message(tz: ZoneInfo, tz_name: str, days_ahead: int = 0) -> str:
    now = datetime.now(tz)
    target = now.date() + timedelta(days=days_ahead)
    events = fetch_events(target, tz)
    if days_ahead == 0:
        # The daily message goes out late morning; drop matches that
        # already finished (e.g. a 00:00 kickoff) but keep live ones.
        events = [e for e in events
                  if e["start"] + timedelta(hours=2) >= now]
    message = format_message(events, target, tz_name)
    if "BOXING" in selected_competitions() and target.weekday() == 6:
        # Sunday: the week's boxing bouts. Other days, today's bout
        # already appears in the day's events above.
        week = [(day, name) for day, name in upcoming_boxing(target, 50)
                if day < target + timedelta(days=7)]
        lines = ["", "🥊 نزالات البوكسينغ هالأسبوع:"]
        if week:
            for day, name in week:
                lines.append(f"• {day.strftime('%d/%m')} | {name}")
        else:
            lines.append("• ما في نزالات بوكسينغ هالأسبوع.")
        message += "\n" + "\n".join(lines)
    return message


# --- Telegram ---

def telegram_api(token: str, method: str, params: dict, timeout: int = 30) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(params).encode()
    request = urllib.request.Request(url, data=data,
                                     headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def send_message(token: str, chat_id: int | str, text: str) -> None:
    chunks = [text[i:i + 4000] for i in range(0, len(text), 4000)] or [text]
    for chunk in chunks:
        telegram_api(token, "sendMessage", {"chat_id": chat_id, "text": chunk})


def load_subscribers() -> set[int]:
    try:
        return set(json.loads(SUBSCRIBERS_FILE.read_text(encoding="utf-8")))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()


def save_subscribers(subscribers: set[int]) -> None:
    SUBSCRIBERS_FILE.write_text(json.dumps(sorted(subscribers)), encoding="utf-8")


def handle_command(token: str, chat_id: int, text: str, tz: ZoneInfo,
                   tz_name: str, subscribers: set[int]) -> None:
    command = text.strip().split()[0].lower() if text.strip() else ""
    try:
        if command in ("/start", "/subscribe"):
            subscribers.add(chat_id)
            save_subscribers(subscribers)
            send_message(token, chat_id,
                         "أهلًا! صرت مشترك، وكل يوم رح توصلك أحداث اليوم "
                         "مع الساعة والقنوات العربية والفرنسية. "
                         "جرّب /today لليوم و/tomorrow لبكرا.")
        elif command == "/stop":
            subscribers.discard(chat_id)
            save_subscribers(subscribers)
            send_message(token, chat_id,
                         "تم إلغاء الاشتراك. فيك ترجع بأي وقت بـ /start.")
        elif command == "/today":
            send_message(token, chat_id, daily_message(tz, tz_name, 0))
        elif command == "/tomorrow":
            send_message(token, chat_id, daily_message(tz, tz_name, 1))
        elif command == "/help":
            send_message(token, chat_id,
                         "/today أحداث اليوم\n/tomorrow أحداث بكرا\n"
                         "/start اشتراك بالرسالة اليومية\n/stop إلغاء الاشتراك")
    except Exception as exc:
        print(f"Warning: command {command} failed: {exc}", file=sys.stderr)
        try:
            send_message(token, chat_id, "صار في مشكلة بجلب الأحداث، جرّب بعد شوي.")
        except Exception:
            pass


def run_bot(token: str, tz: ZoneInfo, tz_name: str) -> None:
    send_time = os.environ.get("SEND_TIME", "09:00")
    fixed_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    subscribers = load_subscribers()
    offset = 0
    last_sent_day: date | None = None
    print(f"Bot running. Daily send at {send_time} {tz_name}.", flush=True)
    while True:
        now = datetime.now(tz)
        if now.strftime("%H:%M") >= send_time and last_sent_day != now.date():
            targets = set(subscribers)
            if fixed_chat:
                targets.add(int(fixed_chat))
            if targets:
                try:
                    message = daily_message(tz, tz_name, 0)
                    for chat_id in targets:
                        try:
                            send_message(token, chat_id, message)
                        except Exception as exc:
                            print(f"Warning: send to {chat_id} failed: {exc}",
                                  file=sys.stderr)
                except Exception as exc:
                    print(f"Warning: daily fetch failed: {exc}", file=sys.stderr)
            last_sent_day = now.date()
        try:
            result = telegram_api(token, "getUpdates",
                                  {"offset": offset, "timeout": 25}, timeout=35)
            for update in result.get("result", []):
                offset = update["update_id"] + 1
                message = update.get("message") or {}
                chat_id = (message.get("chat") or {}).get("id")
                text = message.get("text", "")
                if chat_id and text.startswith("/"):
                    handle_command(token, chat_id, text, tz, tz_name, subscribers)
        except Exception as exc:
            print(f"Warning: polling failed: {exc}", file=sys.stderr)
            time.sleep(5)


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily sports events Telegram bot.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the message instead of sending it via Telegram.")
    parser.add_argument("--tomorrow", action="store_true",
                        help="With --dry-run, show tomorrow's events.")
    parser.add_argument("--send-daily", action="store_true",
                        help="Send today's message once to TELEGRAM_CHAT_ID "
                             "and exit (for GitHub Actions / cron).")
    args = parser.parse_args()

    tz_name = os.environ.get("TIMEZONE", "Asia/Dubai")
    tz = ZoneInfo(tz_name)

    if args.dry_run:
        print(daily_message(tz, tz_name, 1 if args.tomorrow else 0))
        return 0

    token = (os.environ.get("BOT2_TELEGRAM_BOT_TOKEN", "").strip()
             or os.environ.get("TELEGRAM_BOT_TOKEN", "").strip())
    if not token:
        print("TELEGRAM_BOT_TOKEN is not set. Create a bot with @BotFather "
              "and export its token.", file=sys.stderr)
        return 1
    if args.send_daily:
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        if not chat_id:
            print("TELEGRAM_CHAT_ID is not set.", file=sys.stderr)
            return 1
        message = daily_message(tz, tz_name, 0)
        # TELEGRAM_CHAT_ID may hold several ids separated by commas,
        # e.g. his own chat plus a group.
        for target in [c.strip() for c in chat_id.split(",") if c.strip()]:
            try:
                send_message(token, target, message)
            except Exception as exc:
                print(f"Warning: send to {target} failed: {exc}",
                      file=sys.stderr)
        print("Daily message sent.")
        return 0
    run_bot(token, tz, tz_name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
