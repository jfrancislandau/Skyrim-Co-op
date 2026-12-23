// Offline test of modlist/patches/str-quest-view/coop-quest-view.js behind the real coop-autojoin.js, against a fake
// Skyrim Together bridge and a small fake page. Run: node tools/tests/coop-quest-view.test.js
"use strict";
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const path = require("path");
const patches = path.join(__dirname, "..", "..", "modlist", "patches");
const autojoin = fs.readFileSync(path.join(patches, "str-autojoin", "coop-autojoin.js"), "utf8");
const src = fs.readFileSync(path.join(patches, "str-quest-view", "coop-quest-view.js"), "utf8");

function element(tag) {
  const e = { tag, className: "", style: {}, children: [], listeners: {}, scrollTop: 0, text: "" };
  Object.defineProperty(e, "textContent", {
    get: () => e.text + e.children.map((c) => c.textContent).join(""),
    set: (v) => { e.text = String(v); e.children = []; },
  });
  Object.defineProperty(e, "innerHTML", { set: () => { throw new Error("text from another PC must not become HTML"); } });
  Object.defineProperty(e, "firstChild", { get: () => e.children[0] || null });
  e.appendChild = (c) => { e.children.push(c); return c; };
  e.insertBefore = (c, before) => { e.children.splice(before ? e.children.indexOf(before) : e.children.length, 0, c); return c; };
  e.removeChild = (c) => { assert(e.children.includes(c)); e.children.splice(e.children.indexOf(c), 1); };
  e.addEventListener = (name, fn) => { e.listeners[name] = fn; };
  e.all = () => e.children.flatMap((c) => [c, ...c.all()]);
  e.box = { top: 0, bottom: 0, left: 0, right: 0, height: 0 };
  e.getBoundingClientRect = () => e.box;
  e.querySelector = (q) => e.all().find((c) => c.className.split(" ").includes(q.slice(1))) || null;
  return e;
}

function makeEnv(options) {
  const o = Object.assign({ store: {}, autojoin: true }, options);
  let now = 1000000, nextId = 1;
  const timers = [], native = new Map(), menu = [];
  const bridge = { on: (name, fn) => { if (!native.has(name)) native.set(name, fn); } };
  for (const n of ["connect", "disconnect", "launchParty", "acceptPartyInvite", "createPartyInvite", "leaveParty", "changePartyLeader"]) bridge[n] = () => {};
  // Heights as the browser gives them, roughly: 1.4 em a line in the list, 3.5 em for the title and the edges, 3 em for the button.
  const em = () => parseFloat(document.body.children.find((c) => c.id === "coop-quests").style.fontSize);
  const createElement = (tag) => {
    const e = element(tag);
    Object.defineProperty(e, "scrollHeight", { get: () => 1.4 * em() * e.children.length });
    Object.defineProperty(e, "offsetHeight", { get: () => (e.id === "coop-quests" ? (e.className === "all" ? 6.5 : 3.5) * em() : 0) });
    return e;
  };
  const document = { createElement, head: element("head"), body: element("body") };
  document.body.appendChild(element("app-root"));
  document.querySelector = (q) => document.body.querySelector(q);
  const env = { rem: 16, store: o.store, file: null, loads: 0, document, menu };
  const append = document.head.appendChild;
  document.head.appendChild = (e) => {
    append(e);
    if (e.tag === "script") {   // the browser loads it a moment later
      ctx.setTimeout(() => {
        if (!e.src.startsWith("../logs/coop-quest-data.js?")) return e.onerror && e.onerror();
        env.loads++;
        if (env.file === null) return e.onerror();
        try { vm.runInContext(env.file, ctx); } catch (err) { /* cut off in the middle: a syntax error in the console */ }
        e.onload();
      }, 5);
    }
    return e;
  };
  const ctx = {
    console: { log: () => {} }, document, skyrimtogether: bridge,
    localStorage: {
      getItem: (k) => (k in env.store ? env.store[k] : null),
      setItem: (k, v) => { env.store[k] = String(v); }, removeItem: (k) => { delete env.store[k]; },
    },
    setTimeout: (fn, ms) => { timers.push({ id: nextId, at: now + ms, fn }); return nextId++; },
    clearTimeout: (id) => { const i = timers.findIndex((t) => t.id === id); if (i >= 0) timers.splice(i, 1); },
    innerWidth: 1920, innerHeight: 1080, getComputedStyle: () => ({ fontSize: env.rem + "px" }), addEventListener: (name, fn) => { env.resized = fn; },
    Date: { now: () => now }, JSON, Object, Array, String, parseInt, Math,
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  if (o.autojoin) vm.runInContext(autojoin, ctx);
  vm.runInContext(src, ctx);
  for (const ev of ["connect", "partyInfo", "activate"]) ctx.skyrimtogether.on(ev, (...a) => menu.push([ev, ...a]));

  env.ctx = ctx;
  env.fire = (name, ...args) => { const fn = native.get(name); if (fn) fn(...args); };
  env.advance = (ms) => {
    const end = now + ms;
    for (;;) {
      timers.sort((a, b) => a.at - b.at || a.id - b.id);
      if (!timers.length || timers[0].at > end) break;
      const t = timers.shift();
      now = t.at;
      t.fn();
    }
    now = end;
  };
  let n = 0;
  env.write = (peers, test) => {   // as Peers::File in tools/quest-view/quests.h writes it
    const list = Object.keys(peers).map((name) => ({ name, log: typeof peers[name] === "string" ? peers[name] : JSON.stringify(peers[name]) }));
    env.file = "window.coopQuestData&&coopQuestData(" + JSON.stringify({ n: ++n, test: test ? 1 : 0, peers: list }) + ");\n";
  };
  env.panel = () => { const p = document.body.children.find((c) => c.id === "coop-quests"); return p && p.style.display !== "none" ? p : null; };
  env.lines = () => { const p = env.panel(); return p ? p.all().filter((c) => c.className !== "list" && c.tag !== "button").map((c) => c.textContent) : null; };
  env.join = (leader) => {   // as the server announces it: me 1, the host 2
    env.fire("enterGame");
    env.fire("setLocalPlayerId", 1);
    env.fire("connect");
    env.fire("playerConnected", 2, "Anna", 5, "Whiterun");
    env.fire("partyInfo", [2, 1], leader === undefined ? 2 : leader);
  };
  return env;
}

const quest = (n, o, a, t) => ({ n, t: t === undefined ? 8 : t, a: a ? 1 : 0, o: [].concat(o) });
const log = (quests, more) => ({ v: 1, quests, more: more || 0 });
const STORM = quest("Before the Storm", "Talk to the Jarl of Whiterun", true, 1);
const HEAD = "Anna\u2019s quests";
let pass = 0;
function test(name, fn) { fn(); pass++; console.log("ok -", name); }

test("the leader's list shows for 15 s when it first arrives", () => {
  const e = makeEnv();
  e.write({ Anna: log([STORM]) });
  e.join();
  assert.strictEqual(e.panel(), null);
  e.advance(3100);
  assert.deepStrictEqual(e.lines(), [HEAD, "Before the Storm", "Talk to the Jarl of Whiterun"]);
  assert.strictEqual(e.panel().className, "few");
  assert.strictEqual(e.document.body.children[0].id, "coop-quests");   // under STR's own windows
  e.advance(14000);
  assert(e.panel());
  e.advance(1500);
  assert.strictEqual(e.panel(), null);
});

test("a new objective shows, first; one that is done, or nothing new, doesn't", () => {
  const e = makeEnv();
  const three = [STORM, quest("A", "a1", true), quest("B", "b1"), quest("C", ["c1", "c2", "c3"])];
  e.write({ Anna: log(three) });
  e.join();
  e.advance(3100);
  assert.deepStrictEqual(e.lines(), [HEAD, "Before the Storm", STORM.o[0], "A", "a1", "B", "b1", "+1 more quest (F2)"]);
  e.advance(20000);
  e.write({ Anna: log([STORM, three[1], three[3]]) });   // B is finished
  e.advance(6000);
  assert.strictEqual(e.panel(), null);
  e.write({ Anna: log([STORM, three[1], quest("C", ["c1", "c2", "c3", "c4"])]) });
  e.advance(3100);
  assert.deepStrictEqual(e.lines(), [HEAD, "C", "c4", "c1", "+2 more", "Before the Storm", STORM.o[0], "A", "a1"]);
  e.advance(20000);
  assert.strictEqual(e.panel(), null);
});

test("F2 shows everything, side activities under one heading, and what didn't fit", () => {
  const e = makeEnv();
  e.write({ Anna: log([quest("", "Kill the giant", false, 6), STORM, quest("Named", ["x", "y", "z"], true, 6)], 2) });
  e.join();
  e.advance(30000);
  assert.strictEqual(e.panel(), null);
  e.fire("activate");
  assert.strictEqual(e.panel().className, "all");
  assert.deepStrictEqual(e.lines(), [HEAD, "Miscellaneous", "x", "y", "z", "Kill the giant", "Before the Storm", STORM.o[0], "+2 more quests"]);
  assert.deepStrictEqual(e.panel().all().filter((c) => /^quest/.test(c.className)).map((c) => c.className), ["quest tracked", "quest tracked"]);
  e.panel().querySelector(".list").scrollTop = 40;
  e.write({ Anna: log([STORM]) });
  e.advance(3100);
  assert.strictEqual(e.panel().querySelector(".list").scrollTop, 40);
  e.fire("deactivate");
  assert.strictEqual(e.panel(), null);
});

test("Keep on screen stays, across restarts too, and can be taken back", () => {
  const e = makeEnv();
  e.write({ Anna: log([STORM]) });
  e.join();
  e.advance(30000);
  e.fire("activate");
  const button = () => e.panel().children.find((c) => c.tag === "button");
  assert.strictEqual(button().textContent, "Keep on screen");
  button().listeners.click();
  assert.strictEqual(button().textContent, "Show only when something changes");
  e.fire("deactivate");
  e.advance(60000);
  assert.strictEqual(e.panel().className, "few");
  const again = makeEnv({ store: e.store });
  again.write({ Anna: log([STORM]) });
  again.join();
  again.advance(60000);
  assert(again.panel());
  again.fire("activate");
  again.panel().children.find((c) => c.tag === "button").listeners.click();
  again.fire("deactivate");
  assert.strictEqual(again.panel(), null);
});

test("a ticked side quest is in the short list: the first 15 s, and with Keep on screen", () => {
  const quests = [STORM, quest("A", "a1"), quest("B", "b1"), quest("C", "c1"), quest("", "Kill the giant", false, 6), quest("", ["Collect the bounty"], true, 6),
                  quest("", "Deliver the letter", false, 6)];
  const few = [HEAD, "Miscellaneous", "Collect the bounty", "Kill the giant", "+1 more", "Before the Storm", STORM.o[0], "A", "a1", "+2 more quests (F2)"];
  const e = makeEnv({ store: { "coop-quest-view.keep": "1" } });
  e.write({ Anna: log(quests) });
  e.join();
  e.advance(3100);
  assert.deepStrictEqual(e.lines(), few);
  e.advance(60000);
  assert.deepStrictEqual(e.lines(), few);
  const none = makeEnv();   // nothing ticked there: after the quests, as in the journal
  none.write({ Anna: log(quests.map((q) => Object.assign({}, q, { a: 0 }))) });
  none.join();
  none.advance(3100);
  assert.deepStrictEqual(none.lines(), [HEAD, "Before the Storm", STORM.o[0], "A", "a1", "B", "b1", "+2 more quests (F2)"]);
});

test("a loading screen (exitGame, enterGame) neither forgets the list nor shows it again", () => {
  const e = makeEnv();
  e.write({ Anna: log([STORM]) });
  e.join();
  e.advance(30000);
  for (const away of [0, 20, 8000, 120000]) {   // a frame, a door, a long one
    e.fire("exitGame");
    e.advance(away);
    e.fire("enterGame");
    assert.strictEqual(e.panel(), null);
    e.advance(5000);
    assert.strictEqual(e.panel(), null);
  }
  e.fire("activate");
  assert.deepStrictEqual(e.lines(), [HEAD, "Before the Storm", STORM.o[0]]);
  e.fire("exitGame");
  assert.strictEqual(e.panel(), null);
});

test("a door in the middle of the 15 s: the rest comes after it, and so does what the leader did meanwhile", () => {
  const e = makeEnv();
  e.write({ Anna: log([STORM]) });
  e.join();
  e.advance(3100 + 5000);
  e.fire("exitGame");
  assert.strictEqual(e.panel(), null);
  e.advance(20000);
  e.fire("enterGame");
  assert(e.panel());
  e.advance(9000);
  assert(e.panel());
  e.advance(1500);
  assert.strictEqual(e.panel(), null);
  e.fire("exitGame");
  e.write({ Anna: log([STORM, quest("New", "n1")]) });
  e.advance(20000);
  assert.strictEqual(e.panel(), null);
  e.fire("enterGame");
  assert.deepStrictEqual(e.lines(), [HEAD, "New", "n1", "Before the Storm", STORM.o[0]]);
  e.advance(14000);
  assert(e.panel());
  e.advance(1500);
  assert.strictEqual(e.panel(), null);
});

test("a real disconnect, or a leader who is gone, does clear the list", () => {
  for (const gone of [["disconnect"], ["playerDisconnected", 2, "Anna"], ["partyInfo", [1], 1]]) {
    const e = makeEnv();
    e.write({ Anna: log([STORM]) });
    e.join();
    e.advance(5000);
    e.fire("exitGame");
    e.fire(...gone);
    e.fire("enterGame");
    assert.strictEqual(e.panel(), null);
    e.fire("activate");
    assert.strictEqual(e.panel(), null);
    e.fire("deactivate");
    e.join();
    assert(e.panel());   // news again
  }
});

// STR's party list, as the browser measures it.
function partyList(e) {
  const list = element("div");
  list.className = "group-container";
  e.document.body.appendChild(list);
  return { list, at: (left, top, width, height) => { list.box = { left, top, right: left + width, bottom: top + height, height }; } };
}
function rect(e) {
  const p = e.panel().style, px = (x) => { assert(/^-?\d+px$/.test(x), x); return parseInt(x, 10); };
  const bottom = e.ctx.innerHeight - px(p.bottom);
  return { left: px(p.left), right: px(p.left) + px(p.width), top: bottom - px(p.maxHeight), bottom, font: px(p.fontSize) };
}

test("it stands between Skyrim's messages, the party list and the bars, wherever the party list is", () => {
  const e = makeEnv();
  const party = partyList(e);
  e.write({ Anna: log([STORM]) });
  e.join();
  const fit = () => { e.advance(3100); const r = rect(e); return [r.left, r.top, r.bottom]; };
  assert.deepStrictEqual(fit(), [19, 238, 888]);   // no party list drawn: 22% down to 12 lines from the bottom
  party.at(0, 32, 307, 298);
  assert.deepStrictEqual(fit(), [19, 338, 888]);
  party.at(1600, 32, 307, 298);   // moved to the right in STR's settings
  assert.deepStrictEqual(fit(), [19, 238, 888]);
  party.at(0, 750, 307, 298);     // bottom left
  assert.deepStrictEqual(fit(), [19, 238, 742]);
  party.at(0, 32, 307, 219);
  e.fire("activate");
  assert.deepStrictEqual(fit(), [19, 259, 644]);   // above STR's menu and chat
  assert.strictEqual(rect(e).font, 18);
  e.ctx.innerWidth = 3840;
  e.ctx.innerHeight = 2160;
  e.resized();
  assert.deepStrictEqual([rect(e).bottom, rect(e).font], [1400, 37]);
});

test("it stays on the left, off the Spell Hotkeys window, and the F2 list is usable, whatever STR's settings are", () => {
  const many = Array.from({ length: 15 }, (_, i) => quest("Quest " + i, ["Do this", "And that"], i < 2));
  const e = makeEnv({ store: { "coop-quest-view.keep": "1" } });
  const party = partyList(e);
  e.write({ Anna: log(many) });
  e.join();
  e.advance(3100);
  const css = e.document.head.children.find((c) => c.tag === "style").textContent;
  const rule = css.match(/#coop-quests\{([^}]*)\}/)[1];
  assert(/position:fixed/.test(rule));
  assert(!/(^|;)(left|right|top|bottom|inset|width|max-height|margin|transform|float|direction)\b/.test(rule), rule);   // place() says where
  let cases = 0;
  for (const [W, H] of [[1280, 720], [1280, 1024], [1920, 1080], [1920, 1200], [2560, 1080], [3840, 2160]]) {
    for (const rem of [10, 12, 16, 20, 26]) {
      for (const members of [0, 1, 3]) {
        for (const x of [0, 5, 10, 20, 25, 30, 45, 60, 84]) {
          for (const y of [2, 3, 10, 20, 30, 40, 50]) {
            for (const menu of [false, true]) {
              Object.assign(e.ctx, { innerWidth: W, innerHeight: H });
              e.rem = rem;
              party.at(x / 100 * W, y / 100 * H, 0.16 * W, members ? 0.02 * W + members * (0.022 * W + 1.9 * rem) : 0);
              e.fire(menu ? "activate" : "deactivate");
              const r = rect(e), key = JSON.stringify({ W, H, rem, members, x, y, menu, r });
              const apart = (o) => r.right <= o.left || r.left >= o.right || r.bottom <= o.top || r.top >= o.bottom;
              const style = e.panel().style;
              assert(style.right === undefined && style.top === undefined, key);
              assert(r.left >= 0 && r.right <= W * 2 / 3, key);              // the spell window begins there
              assert(r.top >= 0.21 * H && r.bottom <= 0.901 * H, key);       // Skyrim's messages, the bars
              if (members) assert(apart(party.list.box), key);
              const upper = menu ? 0.3 * H + 6 * rem : 11.5 * rem;           // the menu's buttons and the chat; or five chat lines
              assert(apart({ left: 0, right: rem + Math.max(0.32 * W, menu ? 31 * rem : 0), top: H - upper, bottom: H }), key);
              const lines = (r.bottom - r.top - (menu ? 6.5 : 3.5) * r.font) / (1.4 * r.font);
              assert(r.font >= Math.round(0.017 * H), key);
              assert(lines >= (!menu ? 9.8 : H === 720 && rem === 26 ? 4.5 : 7), key + " " + lines);   // the short one: all ten
              cases++;
            }
          }
        }
      }
    }
  }
  assert.strictEqual(cases, 11340);
});

test("the leader, and someone without a party, see nothing", () => {
  const e = makeEnv();
  e.write({ Anna: log([STORM]) });
  e.join(1);
  e.advance(5000);
  e.fire("activate");
  assert.strictEqual(e.panel(), null);
  e.fire("partyInfo", [2, 1], 2);   // leadership goes back
  assert(e.panel());
  e.fire("partyLeft");
  assert.strictEqual(e.panel(), null);
  e.fire("partyCreated");
  assert.strictEqual(e.panel(), null);
});

test("gone after a disconnect or a quit to the main menu, back after the next join", () => {
  const e = makeEnv();
  e.write({ Anna: log([STORM]) });
  e.join();
  e.advance(5000);
  assert(e.panel());
  e.fire("disconnect");
  assert.strictEqual(e.panel(), null);
  const loads = e.loads;
  e.advance(30000);
  assert.strictEqual(e.loads, loads);   // not connected: the file is left alone
  e.join();
  assert.deepStrictEqual(e.lines(), [HEAD, "Before the Storm", STORM.o[0]]);
  e.fire("exitGame");
  assert.strictEqual(e.panel(), null);
});

test("the right player's list, whatever the messages made of the name", () => {
  const e = makeEnv();
  e.write({ Carl: log([quest("Wrong", "no")]), "An_na B": log([STORM]) });
  e.join();
  e.fire("playerConnected", 3, "Carl");
  e.fire("playerConnected", 2, " An|na  B ");
  e.advance(3100);
  assert.deepStrictEqual(e.lines(), ["An_na B\u2019s quests", "Before the Storm", STORM.o[0]]);
  e.fire("partyInfo", [1, 2, 3], 3);
  assert.strictEqual(e.lines()[1], "Wrong");
  e.write({ "Someone else": log([STORM]) });   // the only other player
  e.advance(3100);
  assert.strictEqual(e.lines()[1], "Before the Storm");
});

test("nothing received, no open quests", () => {
  const e = makeEnv();
  e.join();
  e.advance(5000);
  assert.strictEqual(e.panel(), null);
  e.fire("activate");
  assert.deepStrictEqual(e.lines(), [HEAD, "Nothing received yet."]);
  e.write({ Anna: log([]) });
  e.advance(31000);
  assert.deepStrictEqual(e.lines(), [HEAD, "No open quests."]);
  e.fire("deactivate");
  assert.strictEqual(e.panel(), null);
});

test("a missing file is tried less often; a half-written one is read again", () => {
  const e = makeEnv();
  e.join();
  e.advance(3100);
  assert.strictEqual(e.loads, 1);
  e.advance(29000);
  assert.strictEqual(e.loads, 1);
  e.write({ Anna: log([STORM]) });
  const whole = e.file;
  e.file = whole.slice(0, 60);
  e.advance(2000);
  assert.strictEqual(e.loads, 2);
  assert.strictEqual(e.panel(), null);
  e.file = whole;
  e.advance(3100);
  assert(e.panel());
  assert.strictEqual(e.document.head.children.filter((c) => c.tag === "script").length <= 2, true);   // tags are taken out again
});

test("rubbish from the other PC is ignored, and markup stays text", () => {
  const e = makeEnv();
  e.write({ Anna: log([quest("<b>Bold</b>", "<img src=x onerror=alert(1)>")]) });
  e.join();
  e.advance(3100);
  const good = [HEAD, "<b>Bold</b>", "<img src=x onerror=alert(1)>"];
  assert.deepStrictEqual(e.lines(), good);
  for (const bad of ["{oops", "{}", '{"v":2,"quests":[]}', '{"v":1,"quests":7}', "null"]) {
    e.write({ Anna: bad });
    e.advance(3100);
  }
  e.fire("activate");
  e.advance(4000);
  assert.deepStrictEqual(e.lines(), good);
  e.write({ Anna: { v: 1, quests: [null, 5, { n: 3 }, { n: 4, o: [7] }] } });
  e.advance(3100);
  assert.deepStrictEqual(e.lines(), [HEAD, "4", "7"]);
});

test("test switch: your own list, without a party", () => {
  const e = makeEnv();
  e.write({ Me: log([STORM]) }, true);
  e.fire("enterGame");
  e.fire("setLocalPlayerId", 1);
  e.fire("connect");
  e.advance(3100);
  assert.deepStrictEqual(e.lines(), ["Me\u2019s quests", "Before the Storm", STORM.o[0]]);
});

test("STR's menu still gets every event; without the auto-join script this one stays out of the way", () => {
  const e = makeEnv();
  e.join();
  e.fire("activate");
  assert.deepStrictEqual(e.menu.map((m) => m[0]), ["connect", "partyInfo", "activate"]);
  const alone = makeEnv({ autojoin: false });
  alone.join();
  assert.deepStrictEqual(alone.menu.map((m) => m[0]), ["connect", "partyInfo"]);
  assert.strictEqual(alone.ctx.coopQuestData, undefined);
});

console.log(pass + " tests passed");
