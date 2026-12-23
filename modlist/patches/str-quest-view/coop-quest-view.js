/*
 * Co-op quest view for Skyrim Together Reborn's overlay (STR 1.8.4): shows the party leader's open quests and their
 * current objectives on the other players' screens, top right.
 *
 * Source: modlist/patches/str-quest-view/coop-quest-view.js in the co-op project. `skymod build` copies it to
 * SkyrimTogetherReborn/UI/ and adds one <script> tag to index.html (install.json "patches"), on both PCs. It loads
 * after coop-autojoin.js, which lets more than one script listen to the game's events.
 *
 * Why: STR sends a quest's stage once, to whoever is in the party at that moment, and leaves side activities out. The
 * other journal can't be trusted to show what the group is doing. This panel only shows text; it touches no quest.
 *
 * What the player sees: a few lines for 15 s when the list first arrives and when the leader gets a new objective, and
 * the whole list while the F2 menu is open. "Keep on screen" there leaves the few lines up. The leader sees nothing new.
 *
 * How: the Co-op Quest View plugin (tools/quest-view) sends each player's journal to the others and writes what it gets
 * to ../logs/coop-quest-data.js, one call of coopQuestData(). This script loads that file again every few seconds.
 */
(function () {
  "use strict";
  var st = window.skyrimtogether;
  if (!st || !st.__coopAutoJoin || window.coopQuestData) {
    return;   // without the auto-join script's fan-out, listening here would take the events away from STR's menu
  }

  var DATA = "../logs/coop-quest-data.js";
  var KEEP_KEY = "coop-quest-view.keep";
  var POLL = 3000, POLL_MISSING = 30000;   // ms; slower when the file isn't there, as each failure goes into a log
  var FLASH = 15000;
  var FEW_QUESTS = 3, FEW_OBJECTIVES = 2;
  var MISC = "Miscellaneous";

  var s = {
    inGame: false,
    connected: false,
    menu: false,       // the F2 menu is open
    localId: null,
    leader: null,      // id of the party's leader; null: no party
    names: {},         // id -> character name
    data: null,        // the last file: {n, test, peers: [{name, log}]}
    from: null,        // whose list is shown
    quests: null,      // [{name, tracked, objectives: [{text, fresh}], fresh}]
    more: 0,
    flashUntil: 0,
    keep: false
  };
  try { s.keep = localStorage.getItem(KEEP_KEY) === "1"; } catch (e) { /* no storage: just not remembered */ }

  // ---------------------------------------------------------------- the list
  function plainName(name) {   // the messages carry names without these
    return String(name).replace(/[|\r\n]/g, "_").replace(/\s+/g, " ").trim();
  }

  function source() {   // whose quests to show: {name, log}, or {name} when nothing came yet
    var peers = s.data ? s.data.peers : [];
    if (!s.inGame || !s.connected) {
      return null;
    }
    if (s.data && s.data.test) {
      return peers[0] || null;   // your own list, sent back to you
    }
    if (s.leader === null || s.leader === s.localId) {
      return null;
    }
    var name = s.names[s.leader];
    for (var i = 0; i < peers.length; i++) {
      if (name !== undefined && plainName(peers[i].name) === plainName(name)) {
        return peers[i];
      }
    }
    return peers.length === 1 ? peers[0] : { name: name || "" };
  }

  function parse(log) {   // -> {quests, more}, or null
    var message;
    try { message = JSON.parse(log); } catch (e) { return null; }
    if (!message || message.v !== 1 || !Array.isArray(message.quests)) {
      return null;
    }
    var quests = [], misc = { name: MISC, tracked: false, objectives: [] };
    message.quests.forEach(function (q) {
      if (!q || !Array.isArray(q.o)) {
        return;
      }
      var side = q.t === 6 || !q.n;   // the journal lists these by objective, under one heading
      var quest = side ? misc : { name: String(q.n), tracked: false, objectives: [] };
      quest.tracked = quest.tracked || !!q.a;
      q.o.forEach(function (text) { quest.objectives.push({ text: String(text), fresh: false }); });
      if (!side) {
        quests.push(quest);
      }
    });
    if (misc.objectives.length) {
      quests.push(misc);
    }
    return { quests: quests, more: message.more > 0 ? Math.floor(message.more) : 0 };
  }

  function markFresh(quests, before) {   // what wasn't on the list before; everything, if there was none
    var known = {}, any = false;
    (before || []).forEach(function (q) {
      q.objectives.forEach(function (o) { known[q.name + "\n" + o.text] = true; });
    });
    quests.forEach(function (q) {
      q.fresh = false;
      q.objectives.forEach(function (o) {
        o.fresh = !known[q.name + "\n" + o.text];
        q.fresh = q.fresh || o.fresh;
      });
      any = any || q.fresh;
    });
    return any;
  }

  function update() {
    var from = source();
    if (!from || from.log === undefined) {
      s.from = from;
      s.quests = null;
      s.flashUntil = 0;
      render();
      return;
    }
    if (!s.from || s.from.name !== from.name || s.from.log !== from.log || !s.quests) {
      var same = s.from && s.from.name === from.name;
      var list = parse(from.log);
      if (list) {
        if (markFresh(list.quests, same ? s.quests : null)) {
          s.flashUntil = Date.now() + FLASH;
          setTimeout(render, FLASH + 50);
        }
        s.quests = list.quests;
        s.more = list.more;
      }
      s.from = from;
    }
    render();
  }

  // ---------------------------------------------------------------- the panel
  var CSS = [
    "#coop-quests{position:fixed;top:12vh;right:1vw;width:22vw;min-width:16rem;color:#ddd;text-shadow:1px 1px 2px #000;",
    "font-size:1.15rem;pointer-events:none;display:flex;flex-direction:column;max-height:60vh}",
    "#coop-quests.few{padding:.6rem .8rem;background:rgba(0,0,0,.5)}",
    "#coop-quests.all{padding:.8rem;background:rgba(0,0,0,.75);border:2px solid #808081;pointer-events:auto}",
    "#coop-quests .head{color:#fff;font-size:1.3rem;padding-bottom:.5rem;border-bottom:1px solid rgba(255,255,255,.35);flex:none}",
    "#coop-quests .list{overflow:hidden;min-height:0}",
    "#coop-quests.all .list{overflow-y:auto}",
    "#coop-quests .quest{margin-top:.6rem;color:#fff}",
    "#coop-quests .tracked:before{content:'';display:inline-block;width:.45em;height:.45em;margin:0 .45em .12em .1em;",
    "background:#fff;transform:rotate(45deg)}",
    "#coop-quests .objective,#coop-quests .note{margin-top:.3rem;padding-left:1em;line-height:1.15em}",
    "#coop-quests .note{color:#aaa}",
    "#coop-quests button{flex:none;margin-top:.8rem;padding:.4rem;font-size:1rem;color:#fff;background:transparent;",
    "border:1px solid #808081}",
    "#coop-quests button:hover{background:rgba(255,255,255,.15)}"
  ].join("");
  var panel = null;

  function add(parent, tag, className, text) {
    var e = document.createElement(tag);
    e.className = className;
    if (text !== undefined) {
      e.textContent = text;   // never as HTML: it comes from another PC
    }
    parent.appendChild(e);
    return e;
  }

  function freshFirst(list) {
    return list.filter(function (x) { return x.fresh; }).concat(list.filter(function (x) { return !x.fresh; }));
  }

  function mode() {
    if (!s.from) {
      return "";
    }
    if (s.menu) {
      return "all";
    }
    return s.quests && s.quests.length && (s.keep || Date.now() < s.flashUntil) ? "few" : "";
  }

  function render() {
    var show = mode();
    if (!show) {
      if (panel) {
        panel.style.display = "none";
      }
      return;
    }
    if (!panel) {
      add(document.head, "style", "", CSS);
      panel = document.createElement("div");
      panel.id = "coop-quests";
      document.body.insertBefore(panel, document.body.firstChild);   // STR's own windows go over it
    }
    var old = panel.querySelector(".list");
    var scrolled = old ? old.scrollTop : 0;
    var all = show === "all";
    panel.className = show;
    panel.style.display = "";
    panel.textContent = "";
    add(panel, "div", "head", (s.from.name || "The party leader") + "\u2019s quests");
    var list = add(panel, "div", "list");
    var quests = s.quests || [];
    var flashing = Date.now() < s.flashUntil;
    var shown = all ? quests : (flashing ? freshFirst(quests) : quests).slice(0, FEW_QUESTS);
    shown.forEach(function (q) {
      add(list, "div", q.tracked ? "quest tracked" : "quest", q.name);
      var objectives = all ? q.objectives : (flashing ? freshFirst(q.objectives) : q.objectives).slice(0, FEW_OBJECTIVES);
      objectives.forEach(function (o) { add(list, "div", "objective", o.text); });
      if (objectives.length < q.objectives.length) {
        add(list, "div", "note", "+" + (q.objectives.length - objectives.length) + " more");
      }
    });
    var hidden = quests.length - shown.length + s.more;
    if (!s.quests) {
      add(list, "div", "note", "Nothing received yet.");
    } else if (!quests.length) {
      add(list, "div", "note", "No open quests.");
    } else if (hidden > 0) {
      add(list, "div", "note", "+" + hidden + (hidden === 1 ? " more quest" : " more quests") + (all ? "" : " (F2)"));
    }
    if (all) {
      var button = add(panel, "button", "", s.keep ? "Show only when something changes" : "Keep on screen");
      button.addEventListener("click", function () {
        s.keep = !s.keep;
        try { localStorage.setItem(KEEP_KEY, s.keep ? "1" : "0"); } catch (e) { /* not remembered */ }
        render();
      });
      list.scrollTop = scrolled;
    }
  }

  // ---------------------------------------------------------------- the file
  window.coopQuestData = function (data) {
    if (!data || !Array.isArray(data.peers) || (s.data && s.data.n === data.n)) {
      return;
    }
    s.data = data;
    update();
  };

  function poll() {
    if (!s.connected || !document.head) {
      setTimeout(poll, POLL);
      return;
    }
    var tag = document.createElement("script");
    var done = function (delay) {
      return function () {
        document.head.removeChild(tag);
        setTimeout(poll, delay);
      };
    };
    tag.src = DATA + "?" + Date.now();   // a new address each time, or the browser gives the old file again
    tag.onload = done(POLL);
    tag.onerror = done(POLL_MISSING);
    document.head.appendChild(tag);
  }

  // ---------------------------------------------------------------- the game's events
  function when(event, change) {
    st.on(event, function () {
      change.apply(null, arguments);
      update();
    });
  }

  when("enterGame", function () { s.inGame = true; });
  when("exitGame", function () { s.inGame = false; });
  when("activate", function () { s.menu = true; });
  when("deactivate", function () { s.menu = false; });
  when("setLocalPlayerId", function (id) { s.localId = id; });
  when("connect", function () { s.connected = true; });
  when("disconnect", function () {
    s.connected = false;
    s.leader = null;
    s.names = {};
  });
  when("playerConnected", function (id, name) { s.names[id] = String(name); });
  when("partyCreated", function () { s.leader = s.localId; });
  when("partyInfo", function (ids, leader) { s.leader = leader; });
  when("partyLeft", function () { s.leader = null; });

  poll();
})();
