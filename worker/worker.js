// Telegram football bot on Cloudflare Workers (free tier).
// Commands: /today, /tomorrow, /help. Daily message via Cron Trigger.
// Secrets (Worker Settings -> Variables and Secrets):
//   TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, WEBHOOK_SECRET (any random text)

const COMPETITIONS = {
  PL: { name: "الدوري الإنجليزي", sportsdb: 4328 },
  PD: { name: "الدوري الإسباني", sportsdb: 4335 },
  CL: { name: "دوري أبطال أوروبا", sportsdb: 4480 },
  AFC: { name: "دوري أبطال آسيا للنخبة", sportsdb: 4719 },
};
const ORDER = ["PL", "PD", "CL", "AFC"];
const TVEVENTS_LEAGUES = {
  "English Premier League": "PL",
  "Spanish La Liga": "PD",
  "UEFA Champions League": "CL",
  "AFC Champions League": "AFC",
  "AFC Champions League Elite": "AFC",
};
const FALLBACK = {
  PL: { arab: ["beIN Sports"], french: ["Canal+", "Canal+ Live 1-19"] },
  PD: { arab: ["beIN Sports"], french: ["DAZN", "Disney+", "Canal+ Live 1-19"] },
  CL: { arab: ["beIN Sports"], french: ["Canal+", "Canal+ Live 1-19"] },
  AFC: { arab: ["beIN Sports"], french: [] },
};
const TZ = "Asia/Dubai";

function uaeDate(offsetDays = 0) {
  const now = new Date(Date.now() + offsetDays * 86400000);
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ }).format(now);
}
function uaeTime(iso) {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: TZ, hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(new Date(iso));
}
function uaeDayOf(iso) {
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ }).format(new Date(iso));
}
function shiftDate(isoDate, days) {
  const d = new Date(isoDate + "T12:00:00Z");
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

function exactChannels(tvChannels) {
  const arab = [], french = [];
  for (const channel of tvChannels || []) {
    if (channel.endsWith("(Ara)")) {
      const name = channel.replace(" (Ara)", "").trim();
      const m = name.match(/^beIN Sports MENA (\d+)$/);
      if (m && !arab.includes("beIN Sport " + m[1])) arab.push("beIN Sport " + m[1]);
    } else if (channel.endsWith("(Fra)")) {
      const name = channel.replace(" (Fra)", "").trim();
      if (!french.includes(name)) french.push(name);
    }
  }
  french.sort((a, b) => (a.includes("Live") ? 0 : 1) - (b.includes("Live") ? 0 : 1) || a.localeCompare(b));
  return { arab, french };
}

async function fetchTVEvents(target) {
  const events = [], seen = new Set();
  for (const offset of [-1, 0, 1]) {
    const day = shiftDate(target, offset);
    try {
      const res = await fetch(
        `https://tvevents.org/api/v1/matches?sport=soccer&date=${day}&limit=1000`,
        { headers: { "User-Agent": "telegram-football-bot/1.0" } });
      if (!res.ok) continue;
      const data = await res.json();
      for (const match of data.matches || []) {
        const key = TVEVENTS_LEAGUES[match.league];
        if (!key || seen.has(match.id) || !match.kickoff_utc) continue;
        if (uaeDayOf(match.kickoff_utc) !== target) continue;
        seen.add(match.id);
        events.push({
          key,
          title: `${match.home_team || "?"} × ${match.away_team || "?"}`,
          start: match.kickoff_utc,
          channels: exactChannels(match.tv_channels),
        });
      }
    } catch (e) { /* source down, fallback covers */ }
  }
  return events;
}

async function fetchSportsDB(target, keys) {
  const events = [];
  for (const key of keys) {
    try {
      const res = await fetch(
        `https://www.thesportsdb.com/api/v1/json/123/eventsday.php?d=${target}&l=${COMPETITIONS[key].sportsdb}`);
      if (!res.ok) continue;
      const data = await res.json();
      for (const ev of data.events || []) {
        const start = ev.strTimestamp ? ev.strTimestamp + "Z" : null;
        if (!start || uaeDayOf(start) !== target) continue;
        events.push({
          key,
          title: (ev.strEvent || "?").replace(" vs ", " × "),
          start,
          channels: { arab: [], french: [] },
        });
      }
    } catch (e) { /* ignore */ }
  }
  return events;
}

async function buildMessage(target) {
  let events = await fetchTVEvents(target);
  const covered = new Set(events.map((e) => e.key));
  const missing = ORDER.filter((k) => !covered.has(k));
  if (missing.length) events = events.concat(await fetchSportsDB(target, missing));

  for (const e of events) {
    e.arabExact = e.channels.arab.length > 0;
    e.frenchExact = e.channels.french.length > 0;
    if (!e.channels.arab.length) e.channels.arab = FALLBACK[e.key].arab;
    if (e.key === "AFC") e.channels.french = [];
    else if (!e.channels.french.length) e.channels.french = FALLBACK[e.key].french;
  }
  events.sort((a, b) =>
    ORDER.indexOf(a.key) - ORDER.indexOf(b.key) || a.start.localeCompare(b.start));

  const header = `🏟 أحداث ${target} (بتوقيت ${TZ})`;
  if (!events.length)
    return header + "\n\nما في أحداث مجدولة بهاليوم بالبطولات المتابَعة.";
  const lines = [header, ""];
  let current = null;
  for (const e of events) {
    if (e.key !== current) {
      current = e.key;
      if (lines[lines.length - 1] !== "") lines.push("");
      lines.push(`🏆 ${COMPETITIONS[e.key].name}`, "");
    } else if (lines[lines.length - 1] !== "") lines.push("");
    lines.push(`🕐 ${uaeTime(e.start)} | ${e.title}`);
    if (e.channels.arab.length)
      lines.push(`📺 عربي: ${e.channels.arab.join("، ")}${e.arabExact ? "" : " (رقم القناة غير مؤكد بعد)"}`);
    if (e.channels.french.length)
      lines.push(`📺 فرنسي: ${e.channels.french.join("، ")}${e.frenchExact ? "" : " (رقم القناة غير مؤكد بعد)"}`);
  }
  lines.push("", "ملاحظة: القناة برقمها من قوائم البث اليومية لما تكون متوفرة، والمصدر المجاني ممكن ما يجيب كل أحداث اليوم.");
  return lines.join("\n");
}

async function sendTelegram(env, chatId, text) {
  await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ chat_id: chatId, text }),
  });
}

export default {
  async fetch(request, env) {
    if (request.method !== "POST") return new Response("ok");
    if (env.WEBHOOK_SECRET &&
        request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET)
      return new Response("forbidden", { status: 403 });
    const update = await request.json().catch(() => null);
    const msg = update && update.message;
    if (!msg || !msg.text) return new Response("ok");
    const chatId = msg.chat.id;
    const cmd = msg.text.trim().split(/\s+/)[0].split("@")[0].toLowerCase();
    let reply = null;
    if (cmd === "/today") reply = await buildMessage(uaeDate(0));
    else if (cmd === "/tomorrow") reply = await buildMessage(uaeDate(1));
    else if (cmd === "/start" || cmd === "/help")
      reply = "أهلًا! الأوامر:\n/today مباريات اليوم\n/tomorrow مباريات بكرا\n\nوكل يوم 11 الصبح بتوقيت الإمارات بتوصلك رسالة مباريات اليوم لحالها.";
    if (reply) await sendTelegram(env, chatId, reply);
    return new Response("ok");
  },

  // Cron Trigger: 0 7 * * *  (07:00 UTC = 11:00 UAE)
  async scheduled(event, env, ctx) {
    ctx.waitUntil((async () => {
      const text = await buildMessage(uaeDate(0));
      await sendTelegram(env, env.TELEGRAM_CHAT_ID, text);
    })());
  },
};
