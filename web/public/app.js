import {
  BUS_QUIET, DAYS_FOR_STATS, ago, arrivalsAt, clock, countBuses, countdown, findStops, health, routeList, troubleFrom,
} from "./logic.js";

const REFRESH = 60_000, SLOW_REFRESH = 600_000, MAP_LIMITS = [[-77.2, 44.7], [-74.6, 45.9]];
const $ = (id) => document.getElementById(id);
const phone = matchMedia("(max-width: 760px)");
const dark = matchMedia("(prefers-color-scheme: dark)").matches;

const state = {
  live: null, trouble: null, arrivals: null, arrivalsTrouble: null, stops: null, stopsTrouble: null,
  picked: new Set(), stop: null, bus: null, clockOffset: 0, noStreets: false,
};
const now = () => Date.now() / 1000 + state.clockOffset;

/** Small helper for building elements. Text is always inserted as text, never as HTML. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name in node && name !== "style") node[name] = value; else node.setAttribute(name, value);
  }
  node.append(...children.filter((child) => child != null));
  return node;
}

function badge(route) {
  const node = el("span", { className: "badge", textContent: route?.name ?? "–" });
  node.style.background = route?.color ? `#${route.color}` : "#6b7a77";
  node.style.color = route?.text ? `#${route.text}` : "#fff";
  return node;
}

/* ---------- downloads ---------- */

async function download(name) {
  try {
    const reply = await fetch(`api/${name}`);
    const text = await reply.text();
    const trouble = troubleFrom(reply.status, reply.ok ? "" : text);
    if (trouble) return { trouble };
    const serverTime = Number(reply.headers.get("X-Server-Time"));
    // Trust the server's clock over the visitor's, unless this copy came from the browser cache.
    if (serverTime && Math.abs(serverTime / 1000 - now()) > 90) state.clockOffset = serverTime / 1000 - Date.now() / 1000;
    return { data: JSON.parse(text), trouble: null };
  } catch {
    return { trouble: troubleFrom(0, "", navigator.onLine) };
  }
}

let timer;
async function refresh() {
  clearTimeout(timer);
  const [live, arrivals] = await Promise.all([download("live"), state.stop ? download("arrivals") : null]);
  if (live.data) state.live = live.data;
  state.trouble = live.trouble;
  if (arrivals) takeArrivals(arrivals);
  drawAll();
  // Nobody is looking at a hidden tab, so save the free daily requests for others.
  if (!document.hidden) timer = setTimeout(refresh, state.trouble === "limit" ? SLOW_REFRESH : REFRESH);
}
function takeArrivals(result) {
  if (result.data) state.arrivals = result.data;
  state.arrivalsTrouble = result.trouble;
}
document.addEventListener("visibilitychange", () => (document.hidden ? clearTimeout(timer) : refresh()));
addEventListener("online", refresh);
addEventListener("offline", () => { state.trouble = "offline"; drawAll(); });

let stopsRequest;
function loadStops() {
  stopsRequest ??= download("stops").then((result) => {
    state.stopsTrouble = result.trouble;
    if (result.data) {
      state.stops = result.data.stops;
      drawStopsOnMap();
    } else stopsRequest = null; // allow another try
    drawStopView();
  });
  return stopsRequest;
}

/* ---------- map ---------- */

let map, popup, mapReady = false, maplibre;
async function startMap() {
  try {
    maplibre = await import("./vendor/maplibre/maplibre-gl.mjs");
    map = new maplibre.Map({
      container: "map", style: `https://tiles.openfreemap.org/styles/${dark ? "dark" : "positron"}`,
      center: [-75.69, 45.40], zoom: phone.matches ? 10.6 : 11.3, minZoom: 9, maxZoom: 18, maxBounds: MAP_LIMITS,
      attributionControl: false, dragRotate: false, pitchWithRotate: false,
    });
  } catch {
    showMapProblem("This browser can't draw the map, but routes and stops still work below.");
    return;
  }
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibre.AttributionControl({ compact: phone.matches }), "bottom-right");
  map.addControl(new maplibre.NavigationControl({ showCompass: false }), "top-right");
  if (phone.matches) map.setPadding({ bottom: 226 });
  await document.fonts.load("800 26px Overpass").catch(() => {});
  let plain = false;
  const usePlainMap = () => { // buses are still useful without streets behind them
    if (mapReady || plain) return;
    plain = state.noStreets = true;
    map.setStyle({ version: 8, sources: {}, layers: [
      { id: "plain", type: "background", paint: { "background-color": dark ? "#1b2b28" : "#e9eeea" } }] });
    drawStatus();
  };
  map.on("error", usePlainMap);
  setTimeout(usePlainMap, 15_000);
  if (map.isStyleLoaded()) addLayers(); else map.once("style.load", addLayers);
}

function showMapProblem(text) {
  $("map").replaceChildren(el("p", { className: "empty", textContent: text }));
}

/** Warm the plain grey street map to match the page. Missing layers are skipped. */
function tintMap() {
  if (dark) return;
  for (const [layer, property, color] of [["background", "background-color", "#f7f1e4"],
    ["water", "fill-color", "#b9d5d3"], ["park", "fill-color", "#dde6cf"],
    ["landuse_residential", "fill-color", "#f0e7d6"]]) {
    if (map.getLayer(layer)) map.setPaintProperty(layer, property, color);
  }
}

function addLayers() {
  tintMap();
  const nothing = { type: "FeatureCollection", features: [] };
  map.addSource("stops", { type: "geojson", data: nothing });
  map.addSource("picked-stop", { type: "geojson", data: nothing });
  map.addSource("buses", { type: "geojson", data: nothing });
  const ink = dark ? "#8fd6c6" : "#1f6b5c", paper = dark ? "#14211f" : "#ffffff";
  map.addLayer({ id: "stops", type: "circle", source: "stops", minzoom: 14, paint: {
    "circle-radius": ["interpolate", ["linear"], ["zoom"], 14, 3.5, 17, 7],
    "circle-color": paper, "circle-stroke-color": ink, "circle-stroke-width": 1.5 } });
  map.addLayer({ id: "picked-stop", type: "circle", source: "picked-stop", paint: {
    "circle-radius": 10, "circle-color": ink, "circle-stroke-color": paper, "circle-stroke-width": 4 } });
  map.addImage("bus-arrow", drawArrow(), { pixelRatio: 2 });
  const size = ["interpolate", ["linear"], ["zoom"], 10, .55, 12, .8, 14, 1];
  const common = { "icon-allow-overlap": true, "icon-ignore-placement": true, "icon-size": size };
  map.addLayer({ id: "bus-arrows", type: "symbol", source: "buses", minzoom: 11.5, filter: ["has", "bearing"],
    layout: { ...common, "icon-image": "bus-arrow", "icon-rotate": ["get", "bearing"], "icon-rotation-alignment": "map" },
    paint: { "icon-opacity": ["get", "opacity"] } });
  map.addLayer({ id: "buses", type: "symbol", source: "buses",
    layout: { ...common, "icon-image": ["get", "icon"], "symbol-sort-key": ["get", "opacity"] },
    paint: { "icon-opacity": ["get", "opacity"] } });

  map.on("click", (event) => {
    const box = [[event.point.x - 8, event.point.y - 8], [event.point.x + 8, event.point.y + 8]];
    const bus = map.queryRenderedFeatures(box, { layers: ["buses"] })[0];
    if (bus) return pickBus(bus.properties.id);
    const stop = map.queryRenderedFeatures(box, { layers: ["stops"] })[0];
    if (stop) pickStop(state.stops.find((s) => s[0] === stop.properties.number));
  });
  for (const layer of ["buses", "stops"]) {
    map.on("mouseenter", layer, () => { map.getCanvas().style.cursor = "pointer"; });
    map.on("mouseleave", layer, () => { map.getCanvas().style.cursor = ""; });
  }
  map.on("zoomend", () => { if (map.getZoom() >= 14) loadStops(); });
  mapReady = true;
  drawBuses();
  drawStopsOnMap();
}

function canvas(width, height, paint) {
  const node = el("canvas", { width, height });
  const pen = node.getContext("2d");
  paint(pen);
  return pen.getImageData(0, 0, width, height);
}
const drawArrow = () => canvas(104, 104, (pen) => {
  pen.fillStyle = dark ? "#edf3f0" : "#17302d";
  pen.beginPath(); pen.moveTo(52, 2); pen.lineTo(66, 24); pen.lineTo(38, 24); pen.fill();
});
function busIcon(route) {
  const name = route?.name ?? "•", id = `bus-${name}-${route?.color}`;
  if (!map.hasImage(id)) {
    const width = 36 + 14 * Math.max(1, name.length);
    map.addImage(id, canvas(width, 44, (pen) => {
      pen.beginPath(); pen.roundRect(3, 3, width - 6, 38, 13);
      pen.fillStyle = route ? `#${route.color}` : "#6b7a77"; pen.fill();
      pen.lineWidth = 3;
      pen.strokeStyle = !route || route.color === "FFFFFF" ? "#6d6e70" : "#ffffff"; pen.stroke();
      pen.fillStyle = route ? `#${route.text}` : "#ffffff";
      pen.font = "800 25px Overpass, sans-serif"; pen.textAlign = "center"; pen.textBaseline = "alphabetic";
      pen.fillText(name, width / 2, 31);
    }), { pixelRatio: 2 });
  }
  return id;
}

/* ---------- drawing ---------- */

const visible = (bus) => !state.picked.size || state.picked.has(bus[4]);

function drawBuses() {
  if (!mapReady) return;
  const show = health({ ...state, now: now() }).showBuses;
  const features = !show ? [] : state.live.buses.filter(visible).map(([id, lat, lon, bearing, route, , seen]) => ({
    type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] },
    properties: { id, icon: busIcon(state.live.routes[route]), ...(bearing !== null && { bearing }),
      opacity: now() - seen > BUS_QUIET ? .45 : 1 },
  }));
  map.getSource("buses").setData({ type: "FeatureCollection", features });
  drawPopup(show);
}

function pickBus(id) {
  state.bus = id;
  drawPopup(true);
  const bus = state.live.buses.find((b) => b[0] === id);
  if (bus && phone.matches) map.easeTo({ center: [bus[2], bus[1]] }); // leaves room for the popup
}

function drawPopup(show) {
  const bus = show && state.bus !== null && state.live?.buses.find((b) => b[0] === state.bus && visible(b));
  if (!bus) {
    state.bus = null;
    popup?.remove();
    return;
  }
  const [id, lat, lon, , routeName, destination, seen] = bus, route = state.live.routes[routeName];
  const content = el("div", { className: "bus" },
    el("div", { className: "top" }, badge(route),
      el("span", { textContent: destination ? `to ${destination}` : route ? "Destination not given" : "No route assigned" })),
    el("div", { className: "seen" }, "Last seen ", el("b", { textContent: ago(now() - seen) }), ` (${clock(seen, true)})`),
    el("div", { className: "seen", textContent: `${route?.train ? "Train" : "Bus"} ${id}` }));
  if (!popup) {
    popup = new maplibre.Popup({ offset: 16, maxWidth: "290px", focusAfterOpen: false });
    popup.on("close", () => { state.bus = null; });
  }
  const keep = state.bus;
  popup.setLngLat([lon, lat]).setDOMContent(content);
  if (!popup.isOpen()) popup.addTo(map);
  state.bus = keep;
}

function drawStopsOnMap() {
  if (!mapReady || !state.stops) return;
  const features = state.stops.map(([number, , lat, lon]) => ({
    type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] }, properties: { number } }));
  map.getSource("stops").setData({ type: "FeatureCollection", features });
}

function drawRoutes() {
  const query = $("route-search").value.trim().toLowerCase();
  const all = health({ ...state, now: now() }).showBuses ? routeList(state.live) : [];
  for (const name of state.picked) { // keep a chosen route listed even when its last bus goes home
    if (all.length && !all.some((route) => route.name === name)) {
      all.unshift({ ...(state.live.routes[name] ?? { long: "" }), name, count: 0 });
    }
  }
  const list = all.filter((route) => route.name.toLowerCase().startsWith(query) || (query.length > 1 && route.long.toLowerCase().includes(query)));
  $("route-clear").hidden = !state.picked.size;
  $("routes").replaceChildren(...list.map((route) => el("li", {},
    el("button", { type: "button", className: "row", "aria-pressed": state.picked.has(route.name), onclick: () => toggleRoute(route.name) },
      badge(route), el("span", { className: "main", textContent: route.long || `Route ${route.name}` }),
      el("span", { className: "count", textContent: `${route.count} ${route.train ? "train" : "bus"}${route.count === 1 ? "" : route.train ? "s" : "es"}` })))));
  if (!list.length) {
    $("routes").append(el("li", { className: "empty", textContent: query && all.length
      ? "No matching route has a bus on the road right now." : "Routes appear here when live buses are available." }));
  }
}

function toggleRoute(name) {
  if (!state.picked.delete(name)) state.picked.add(name);
  drawRoutes();
  drawBuses();
  if (phone.matches) openPanel(false); // get out of the way of the map
  fitToRoutes();
}
function fitToRoutes() {
  if (!mapReady || !state.picked.size) return;
  const buses = state.live.buses.filter(visible);
  if (!buses.length) return;
  const bounds = new maplibre.LngLatBounds();
  buses.forEach((bus) => bounds.extend([bus[2], bus[1]]));
  const padding = phone.matches ? { top: 60, bottom: 60, left: 40, right: 40 } : { top: 80, bottom: 80, left: 430, right: 80 };
  map.fitBounds(bounds, { padding, maxZoom: 14 });
}

function pickStop(stop) {
  state.stop = stop;
  $("stop-search").value = "";
  if (mapReady) {
    map.getSource("picked-stop").setData({ type: "FeatureCollection", features: stop ? [{ type: "Feature", properties: {},
      geometry: { type: "Point", coordinates: [stop[3], stop[2]] } }] : [] });
    if (stop) map.easeTo({ center: [stop[3], stop[2]], zoom: Math.max(map.getZoom(), 14.5), offset: phone.matches ? [0, -190] : [190, 0] });
  }
  if (stop) {
    showTab("stops");
    openPanel(true);
    download("arrivals").then((result) => { takeArrivals(result); drawStopView(); });
  }
  drawStopView();
}

function drawStopView() {
  const query = $("stop-search").value.trim(), view = $("stop-view");
  const message = (text) => view.replaceChildren(el("p", { className: "empty", textContent: text }));
  if (query) {
    if (!state.stops) return message(state.stopsTrouble ? "The stop list could not load. Try again in a minute." : "Loading stops…");
    const found = findStops(state.stops, query);
    if (!found.length) return message("No stop matches that number or street.");
    return view.replaceChildren(el("ul", { className: "rows" }, ...found.map((stop) => el("li", {},
      el("button", { type: "button", className: "row", onclick: () => pickStop(stop) },
        el("span", { className: "main", textContent: stop[1] }), el("span", { className: "count", textContent: stop[0] }))))));
  }
  if (!state.stop) return message("Search for a stop, or zoom in and tap one on the map.");

  const head = el("div", { className: "stop-head" },
    el("div", {}, el("h2", { textContent: state.stop[1] }), el("p", { className: "sub count", textContent: `Stop ${state.stop[0]}` })),
    el("span", { className: "predicted", textContent: "Predicted" }));
  const body = arrivalRows();
  view.replaceChildren(head, typeof body === "string" ? el("p", { className: "empty", textContent: body }) : body);
}

function arrivalRows() {
  const { arrivals, arrivalsTrouble: trouble } = state;
  if (!arrivals) return trouble ? "Predicted times are not available right now." : "Loading predicted times…";
  const status = health({ live: arrivals, trouble, now: now() });
  if (!status.showBuses) return `Predicted times are hidden because they are out of date. The last update was at ${clock(arrivals.feed_time)}.`;
  const list = arrivalsAt(state.stop, arrivals, now());
  if (!list.length) return "No arrivals are predicted here in the next two hours.";
  return el("ul", { className: "rows" }, ...list.map(({ when, route, destination }) => el("li", { className: "row" },
    badge(route), el("span", { className: "main", textContent: destination || route.long || "Destination not given" }),
    el("span", { className: "when" }, el("b", { textContent: countdown(when, now()) }), el("span", { textContent: `predicted ${clock(when)}` })))));
}

function drawStatus() {
  const { live } = state, status = health({ ...state, now: now() });
  $("pulse").dataset.level = status.level;
  $("pulse-text").textContent = live ? (status.level === "ok" ? "Live, " : "") + ago(now() - live.feed_time)
    : status.level === "waiting" ? "Loading" : "No data";
  let { title, text } = status;
  const quiet = status.level === "ok" && !live.buses.length;
  if (quiet) { title = "No buses are reporting right now"; text = "This can happen overnight, when few buses run."; }
  const noStreets = status.level === "ok" && !quiet && state.noStreets;
  if (noStreets) { title = "The street map could not load"; text = "Buses are still live. Reload the page to try the streets again."; }
  const showNotice = quiet || noStreets || ["late", "stale"].includes(status.level);
  $("notice").hidden = !showNotice;
  if ($("notice-text").textContent !== text || $("notice-title").textContent !== title) {
    $("notice-title").textContent = title;
    $("notice-text").textContent = text;
  }
  $("notice").dataset.level = status.level;
  document.body.classList.toggle("no-data", status.level === "stale");
  if (!live) return status;
  $("fact-update").textContent = `${clock(live.feed_time)} (${ago(now() - live.feed_time)})`;
  $("fact-buses").textContent = status.showBuses ? countBuses(live).toLocaleString("en-CA") : "No live data";
  const [first, days] = live.days;
  $("fact-days").textContent = days ? `${days} (since ${new Date(`${first}T12:00:00`).toLocaleDateString("en-CA", { month: "short", day: "numeric", year: "numeric" })})` : "Not enough data yet";
  $("fact-ontime").textContent = days >= DAYS_FOR_STATS ? "Coming soon" : "Not enough data yet";
  return status;
}

let shown = null;
function drawAll() {
  shown = drawStatus().showBuses;
  drawRoutes();
  drawBuses();
  drawStopView();
}
setInterval(() => { // keep the "ago" times honest, and act the moment data becomes stale
  const { showBuses } = drawStatus();
  if (showBuses !== shown) drawAll();
  else if (state.bus !== null) drawPopup(showBuses);
}, 1000);
setInterval(() => { if (state.stop && !$("stop-search").value) drawStopView(); }, 15_000);

/* ---------- controls ---------- */

const TABS = ["buses", "stops", "status"];
function showTab(name) {
  for (const tab of TABS) {
    const on = tab === name;
    $(`tab-${tab}`).setAttribute("aria-selected", on);
    $(`tab-${tab}`).tabIndex = on ? 0 : -1;
    $(`view-${tab}`).hidden = !on;
  }
  if (name === "stops") loadStops();
}
TABS.forEach((name, index) => {
  $(`tab-${name}`).onclick = () => { showTab(name); openPanel(true); };
  $(`tab-${name}`).onkeydown = (event) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    const next = TABS[(index + step + TABS.length) % TABS.length];
    showTab(next);
    $(`tab-${next}`).focus();
  };
});
function openPanel(open) {
  $("panel").classList.toggle("open", open);
  $("handle").setAttribute("aria-expanded", open);
}
$("handle").onclick = () => openPanel(!$("panel").classList.contains("open"));
$("route-search").oninput = drawRoutes;
$("route-search").onfocus = () => openPanel(true);
$("route-clear").onclick = () => { state.picked.clear(); $("route-search").value = ""; drawRoutes(); drawBuses(); };
$("stop-search").oninput = () => { loadStops(); drawStopView(); };
$("stop-search").onfocus = () => { loadStops(); openPanel(true); };

startMap();
refresh();
