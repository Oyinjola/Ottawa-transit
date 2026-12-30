import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ago, arrivalsAt, countBuses, countdown, findStops, health, limitReset, routeList, troubleFrom,
} from "../public/logic.js";

const NOW = 1798661400;
const live = (age, sent = age) => ({ feed_time: NOW - age, published: NOW - sent, buses: [], routes: {} });
const check = (data, trouble = null) => health({ live: data, trouble, now: NOW });

test("fresh data is live", () => assert.equal(check(live(60)).level, "ok"));

test("late data keeps buses but warns", () => {
  const result = check(live(300, 20));
  assert.equal(result.level, "late");
  assert.equal(result.showBuses, true);
  assert.match(result.text, /agency's live feed/);
});

test("stale data hides buses and says whose fault it is", () => {
  const server = check(live(3600)), feed = check(live(3600, 20));
  assert.equal(server.showBuses, false);
  assert.match(server.text, /Our server has stopped/);
  assert.match(feed.text, /agency's live feed/);
});

test("the free limit has its own message", () => {
  assert.match(check(null, "limit").text, /free plan/);
  assert.match(check(live(3600), "limit").text, /free plan/);
  assert.equal(check(live(60), "limit").level, "ok"); // what we already have is still fresh
  assert.equal(limitReset(NOW), "7:00 pm");           // midnight UTC, in winter
});

test("every problem has a message and never shows buses without data", () => {
  for (const trouble of ["limit", "offline", "empty", "server"]) {
    const result = check(null, trouble);
    assert.equal(result.level, "stale");
    assert.equal(result.showBuses, false);
    assert.ok(result.title && result.text);
  }
  assert.equal(check(null).level, "waiting");
});

test("download problems are recognised", () => {
  assert.equal(troubleFrom(200, ""), null);
  assert.equal(troubleFrom(429, "<html>error code: 1027</html>"), "limit");
  assert.equal(troubleFrom(503, "error code: 1027"), "limit");
  assert.equal(troubleFrom(404, '{"error":"no_data_yet"}'), "empty");
  assert.equal(troubleFrom(503, '{"error":"unavailable"}'), "server");
  assert.equal(troubleFrom(0, "", false), "offline");
});

test("times read naturally and never promise extra minutes", () => {
  assert.equal(ago(45), "45 s ago");
  assert.equal(ago(600), "10 min ago");
  assert.equal(countdown(NOW + 119, NOW), "1 min");
  assert.equal(countdown(NOW + 30, NOW), "now");
});

const buses = {
  routes: { 1: { train: true }, 7: { train: false }, 12: { train: false } },
  buses: [["a", 0, 0, null, "12"], ["b", 0, 0, null, "7"], ["c", 0, 0, null, "12"], ["d", 0, 0, null, null], ["t", 0, 0, null, "1"]],
};
test("routes are counted in number order", () => {
  assert.deepEqual(routeList(buses).map((r) => [r.name, r.count]), [["1", 1], ["7", 1], ["12", 2]]);
});
test("trains are not counted as buses", () => assert.equal(countBuses(buses), 4));

const stops = [["3000", "Mackenzie King", 0, 0, ["x", "y"]], ["0043", "Maritime / Great Lakes", 0, 0, ["z"]],
  ["0029", "Famille-Laporte / Géographe", 0, 0, ["q"]]];
test("stops are found by number, words and without accents", () => {
  assert.equal(findStops(stops, "3000")[0][0], "3000");
  assert.equal(findStops(stops, "great mari")[0][0], "0043");
  assert.equal(findStops(stops, "geographe")[0][0], "0029");
  assert.deepEqual(findStops(stops, "  "), []);
});

test("arrivals combine platforms, skip the past and sort by time", () => {
  const data = { routes: { 7: { color: "0057B8" } }, places: ["Carleton"],
    stops: { x: [[NOW - 60, "7", 0], [NOW + 600, "7", 0]], y: [[NOW + 120, "7", 0]] } };
  const list = arrivalsAt(stops[0], data, NOW);
  assert.deepEqual(list.map((a) => a.when - NOW), [120, 600]);
  assert.equal(list[0].destination, "Carleton");
});
