// The rules behind the page, kept apart from the drawing code so they can be tested.

export const LATE = 240;           // seconds: warn that data is running late
export const STALE = 600;          // seconds: stop showing buses at all
export const BUS_QUIET = 300;      // a single bus has not reported for a while
export const DAYS_FOR_STATS = 14;  // days needed before showing performance numbers

export function ago(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 90) return `${s} s ago`;
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 172800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

export function clock(epoch, withSeconds = false) {
  return new Date(epoch * 1000).toLocaleTimeString("en-CA", {
    timeZone: "America/Toronto", hour: "numeric", minute: "2-digit",
    ...(withSeconds && { second: "2-digit" }),
  }).replace("a.m.", "am").replace("p.m.", "pm");
}

/** "2 min", or "now". Rounds down so nobody is told they have more time than they do. */
export function countdown(when, now) {
  const minutes = Math.floor((when - now) / 60);
  return minutes < 1 ? "now" : `${minutes} min`;
}

/** The free limits reset at midnight UTC. */
export function limitReset(now) {
  return clock((Math.floor(now / 86400) + 1) * 86400);
}

/**
 * Decide what the visitor should be told.
 * trouble: null, "limit", "offline", "empty" or "server" (from the latest download attempt).
 * Returns {level: ok|waiting|late|stale, title, text, showBuses}.
 */
export function health({ live, trouble, now }) {
  const limitText = `This site runs on a free plan that has reached its daily limit. Live data returns at about ${limitReset(now)}.`;
  if (!live) {
    if (trouble === "limit") return stale("Paused for today", limitText);
    if (trouble === "offline") return stale("You're offline", "Connect to the internet to see live buses.");
    if (trouble === "empty") return stale("Not enough data yet", "The first update has not arrived. Check back in a few minutes.");
    if (trouble) return stale("Live data is unavailable", "The page could not load bus positions. It will keep trying.");
    return { level: "waiting", title: "Loading live buses", text: "", showBuses: false };
  }
  const age = now - live.feed_time;
  if (age <= LATE) return { level: "ok", title: "Live", text: "", showBuses: true };

  let reason;
  if (trouble === "limit") reason = limitText;
  else if (trouble === "offline") reason = "Your device appears to be offline.";
  else if (trouble) reason = "The page can't reach the live data right now. It will keep trying.";
  else if (now - live.published > LATE) reason = "Our server has stopped sending updates.";
  else reason = "The transit agency's live feed has stopped updating.";

  const last = clock(live.feed_time);
  if (age > STALE) {
    return stale("No live data right now",
      `${reason} The last update was at ${last} (${ago(age)}), so old positions are hidden.`);
  }
  return { level: "late", title: "Data is running late", showBuses: true,
    text: `${reason} Buses are shown where they were at ${last}.` };
}

function stale(title, text) {
  return { level: "stale", title, text, showBuses: false };
}

/** What went wrong with a download, or null. Cloudflare reports its own limit as error 1027. */
export function troubleFrom(status, body, online = true) {
  if (!online) return "offline";
  if (status === 200) return null;
  if (status === 429 || /error code: 1027|daily_limit/.test(body)) return "limit";
  if (status === 404 && body.includes("no_data_yet")) return "empty";
  return "server";
}

/** Trains can be in the same feed, so they are left out of the bus count. */
export const countBuses = (live) => live.buses.filter((bus) => !live.routes[bus[4]]?.train).length;

const byNumber = new Intl.Collator("en", { numeric: true }).compare;

/** Routes with buses on the road now, in number order. */
export function routeList(live) {
  const counts = new Map();
  for (const bus of live?.buses ?? []) if (bus[4]) counts.set(bus[4], (counts.get(bus[4]) ?? 0) + 1);
  return [...counts].map(([name, count]) => ({ ...live.routes[name], name, count }))
    .sort((a, b) => byNumber(a.name, b.name));
}

const plain = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

/** Stops by number or by words in the name, best matches first. */
export function findStops(stops, query, limit = 25) {
  const words = plain(query).split(/[\s/]+/).filter(Boolean);
  if (!words.length) return [];
  const number = plain(query.trim());
  const found = [];
  for (const stop of stops) {
    const code = stop[0].toLowerCase(), name = plain(stop[1]);
    if (code === number) found.push([0, stop]);
    else if (code.startsWith(number)) found.push([1, stop]);
    else if (words.every((word) => name.includes(word))) found.push([name.startsWith(words[0]) ? 2 : 3, stop]);
  }
  return found.sort((a, b) => a[0] - b[0] || byNumber(a[1][1], b[1][1])).slice(0, limit).map((f) => f[1]);
}

/** Upcoming predicted times at a stop, soonest first. */
export function arrivalsAt(stop, arrivals, now, limit = 12) {
  return stop[4].flatMap((id) => arrivals.stops[id] ?? [])
    .filter(([when]) => when >= now - 15)
    .sort((a, b) => a[0] - b[0]).slice(0, limit)
    .map(([when, route, place]) => ({
      when, route: { ...arrivals.routes[route], name: route }, destination: arrivals.places[place],
    }));
}
