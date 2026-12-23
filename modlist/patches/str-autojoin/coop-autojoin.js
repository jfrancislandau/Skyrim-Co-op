/*
 * Co-op auto-join for Skyrim Together Reborn's in-game menu (STR 1.8.4).
 *
 * Source: modlist/patches/str-autojoin/coop-autojoin.js in the co-op project. `skymod build` copies it to
 * SkyrimTogetherReborn/UI/ and adds one <script> tag to index.html (install.json "patches"), on both PCs.
 *
 * What it does:
 *  - Joins the server picked in the Skyrim Co-op window (Host this session, Join friend), or else the last
 *    one you joined by hand, a few seconds after a save loads.
 *  - Reconnects by itself whenever the connection drops (server restart, network blip), trying again
 *    every 30 s until it works. STR's own "reconnect 5 times" never runs in 1.8.4: the game sends the
 *    disconnect event without the flag the menu checks.
 *  - Party: the usual leader's game starts the party when someone else is online and it has none, so the
 *    same player leads every session, whoever runs the server, and the server (bAutoPartyJoin) pulls
 *    everyone else in, now and later. The usual leader is the PC whose first remembered server was its own
 *    (127.x/localhost); that is noted once and kept. If the leader's game hasn't started a party after
 *    45 s, the PC that runs the server does. Quests sync from the leader, so if the leader drops out and
 *    the server hands leadership to someone else, that player's game gives it back when the leader
 *    returns. Party invites are accepted.
 * What pauses it:
 *  - Disconnect in the menu: auto-join stays off, across restarts too, until you next connect by hand or
 *    pick a server in the Skyrim Co-op window.
 *    (The house rules say to disconnect before loading a save, changing appearance or starting a new game.)
 *  - Leave party in the menu: no auto-party until you start or accept one by hand.
 *  - A refused password, a mod mismatch or a version mismatch: no more tries until you connect by hand.
 *
 * The pick: the launcher writes UI/coop-session.js (into the "Local Settings (per player)" mod, or overwrite)
 * before the game starts: window.COOP_SESSION = {id, host, port, password}. Each id counts once, so a server you join by hand
 * after that is remembered instead, until the next pick.
 *
 * How: the game's bridge object (window.skyrimtogether) keeps one listener per event name, and STR's menu
 * takes them all. This script loads before the menu and puts a fan-out in front of on/off, so both get
 * every event. It wraps the menu's own calls only to notice what you did by hand.
 * The server password is kept in this browser's local storage, like the menu's own "Save password" box,
 * and is never logged.
 */
(function () {
  "use strict";
  var st = window.skyrimtogether;
  if (!st || typeof st.on !== "function" || st.__coopAutoJoin) {
    return;
  }
  st.__coopAutoJoin = 1;

  // A test page may set window.COOP_AUTOJOIN_TEST = {target: {host, port, password}} before this script:
  // it then joins that server and keeps its own storage keys, away from a real session's.
  var TEST = window.COOP_AUTOJOIN_TEST || null;
  var TARGET_KEY = TEST ? "coop-autojoin.test-target" : "coop-autojoin.target";
  var PAUSED_KEY = TEST ? "coop-autojoin.test-paused" : "coop-autojoin.paused";
  var LEADS_KEY = TEST ? "coop-autojoin.test-leads" : "coop-autojoin.leads";   // "1": this PC's player leads the party
  var SESSION_KEY = "coop-autojoin.session";      // id of the last pick taken over from the launcher
  var FIRST_JOIN_DELAY = 15000;                   // after a save loads: let the world settle first
  var RETRY_DELAYS = [3000, 10000, 20000, 30000]; // then every 30 s
  var PARTY_DELAY = 6000;                         // lets the server's own auto-join arrive first
  var PARTY_FALLBACK_DELAY = 45000;               // the server's PC, when the usual leader hasn't started one
  var ATTEMPT_TIMEOUT = 60000;                    // an attempt that never reports back (normally ~10 s)
  var FATAL = {
    wrong_password: "the server refused the password",
    mods_mismatch: "your mods don't match the server's (update first)",
    wrong_version: "the Skyrim Together versions differ",
    client_mods_disallowed: "the server refused MO2/SKSE"
  };

  var nat = {};
  ["on", "connect", "disconnect", "launchParty", "acceptPartyInvite", "createPartyInvite", "leaveParty",
   "changePartyLeader"].forEach(function (n) { nat[n] = st[n]; });

  function log(text) {
    try { console.log("[coop-autojoin] " + text); } catch (e) { /* no console */ }
  }

  function callNative(name, args) {
    try {
      return nat[name].apply(st, args || []);
    } catch (err) {
      log(name + " failed: " + err);
    }
    return undefined;
  }

  function stored(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }

  function store(key, value) {
    try {
      if (value === null) { localStorage.removeItem(key); } else { localStorage.setItem(key, value); }
    } catch (e) { /* storage unavailable */ }
  }

  // ---------------------------------------------------------------- state
  var s = {
    inGame: false,
    connected: false,
    current: null,      // the server we are connected to
    attempt: null,      // {auto, target, timer}: a connect we are waiting on
    aborts: 0,          // auto attempts we cancelled for a connect by hand: their disconnect is expected
    abortUntil: 0,
    paused: stored(PAUSED_KEY) === "1",   // Disconnect clicked (kept across restarts)
    fatal: null,        // a refusal that retrying can't fix
    partyOff: false,    // Leave party clicked
    localId: null,
    players: {},        // id -> true, online now
    names: {},          // id -> character name
    party: null,        // {ids, leader}
    returnLeaderTo: null, // name of the leader who dropped out, while we hold leadership for them
    retryTimer: null,
    retryIndex: 0,
    partyTimer: null,
    partyTries: 0,
    announced: false,
    pauseNoted: false,
    failNoted: false
  };

  // ---------------------------------------------------------------- event fan-out
  var listeners = {};

  function hiddenFromMenu(name) {
    if (name !== "disconnect") {
      return false;
    }
    if (s.aborts > 0 && Date.now() < s.abortUntil) {
      return true;   // the auto attempt we cancelled
    }
    return !!(s.attempt && s.attempt.auto && !s.connected);   // a failed auto attempt: no "Disconnected" spam
  }

  function dispatch(name, args) {
    var list = (listeners[name] || []).slice();
    var hide = hiddenFromMenu(name);
    for (var i = 0; i < list.length; i++) {
      if (hide && !list[i].ours) {
        continue;
      }
      try {
        list[i].fn.apply(null, args);
      } catch (err) {
        log("listener for " + name + " threw: " + err);
      }
    }
  }

  function register(name, fn, ours) {
    if (!listeners[name]) {
      listeners[name] = [];
      nat.on.call(st, name, function () { dispatch(name, Array.prototype.slice.call(arguments)); });
    }
    listeners[name].push({ fn: fn, ours: !!ours });
  }

  st.on = function (name, fn) {
    if (typeof name !== "string" || typeof fn !== "function") {
      return nat.on.apply(st, arguments);   // let the bridge report the bad call
    }
    register(name, fn, false);
    return undefined;
  };

  st.off = function (name, fn) {
    var list = listeners[name];
    if (list) {
      listeners[name] = list.filter(function (l) { return l.ours || (fn !== undefined && l.fn !== fn); });
    }
  };

  function toMenu(name, args) {
    (listeners[name] || []).forEach(function (l) {
      if (!l.ours) {
        try { l.fn.apply(null, args); } catch (err) { /* menu not ready */ }
      }
    });
  }

  function note(text) {
    log(text);
    toMenu("message", [4, text, "[Auto-join]"]);   // 4 = local chat, the same way the server's own notes arrive
  }

  // ---------------------------------------------------------------- the remembered server
  function readTarget() {
    if (TEST) {
      return TEST.target || null;
    }
    try {
      var t = JSON.parse(stored(TARGET_KEY) || "null");
      if (t && typeof t.host === "string" && t.host) {
        return t;
      }
    } catch (err) { /* fall through */ }
    // Nothing joined since this script arrived: use the menu's remembered address, if it saved the password too.
    var addr = (stored("last_connected_address") || "").trim();
    var pass = stored("last_connected_password");
    var m = addr.match(/^(.+?)(?::([0-9]+))?$/);
    if (m && pass) {
      return { host: m[1], port: m[2] ? parseInt(m[2], 10) : 10578, password: pass };
    }
    return null;
  }

  function saveTarget(t) {
    store(TARGET_KEY, JSON.stringify({ host: t.host, port: t.port, password: t.password || "" }));
  }

  function takePick() {   // the server picked in the launcher, once per pick
    var p = TEST ? null : window.COOP_SESSION;
    if (!p || !p.id || typeof p.host !== "string" || !p.host || stored(SESSION_KEY) === String(p.id)) {
      return;
    }
    store(SESSION_KEY, String(p.id));
    saveTarget({ host: p.host, port: p.port || 10578, password: p.password });
    s.paused = false;
    store(PAUSED_KEY, null);
    log("using the server picked in the launcher");
  }

  function loadPick() {
    takePick();
    if (typeof document === "undefined" || !document.head) {
      return;
    }
    var tag = document.createElement("script");
    tag.src = "coop-session.js";
    tag.onload = takePick;
    tag.onerror = function () { log("nothing picked in the launcher"); };
    document.head.appendChild(tag);
  }

  function where(t) {
    return t.host + ":" + t.port;
  }

  function isOwnPc(host) {
    var h = String(host).toLowerCase();
    return /^127\./.test(h) || h === "localhost" || h === "::1" || h === "[::1]";
  }

  function isHost() {   // connected to a server on this same PC
    return !!s.current && isOwnPc(s.current.host);
  }

  // Who leads is settled by the first server this PC remembers, and stays: the player who hosted from the start keeps
  // leading when the other one runs the server for a session (one leader for the whole playthrough).
  function settleLeader(target) {
    if (target && stored(LEADS_KEY) === null) {
      store(LEADS_KEY, isOwnPc(target.host) ? "1" : "0");
    }
  }

  function leads() {
    return stored(LEADS_KEY) === "1";
  }

  // ---------------------------------------------------------------- connecting
  function blocked() {
    return !s.inGame || s.connected || !!s.attempt || s.paused || !!s.fatal;
  }

  function clearRetry() {
    if (s.retryTimer) {
      clearTimeout(s.retryTimer);
      s.retryTimer = null;
    }
  }

  function scheduleJoin(delay) {
    clearRetry();
    s.retryTimer = setTimeout(function () {
      s.retryTimer = null;
      autoConnect();
    }, delay);
  }

  function scheduleRetry() {
    scheduleJoin(RETRY_DELAYS[Math.min(s.retryIndex, RETRY_DELAYS.length - 1)]);
    s.retryIndex++;
  }

  function endAttempt() {
    if (s.attempt) {
      clearTimeout(s.attempt.timer);
      s.attempt = null;
    }
  }

  function expectAbort() {
    s.aborts++;
    s.abortUntil = Date.now() + 5000;
  }

  function startAttempt(target, auto) {
    endAttempt();
    var a = { auto: auto, target: target, timer: null };
    a.timer = setTimeout(function () {
      if (s.attempt !== a) {
        return;
      }
      endAttempt();
      if (auto) {   // cancel it, so the next try never overlaps it
        log("no answer from the server; cancelling the attempt");
        expectAbort();
        callNative("disconnect");
        if (!s.retryTimer && !blocked()) {
          scheduleRetry();
        }
      }
    }, ATTEMPT_TIMEOUT);
    s.attempt = a;
  }

  function autoConnect() {
    if (blocked()) {
      return;
    }
    var t = readTarget();
    if (!t) {
      log("no server remembered yet: join once by hand (F2)");
      return;
    }
    if (!s.announced) {
      s.announced = true;
      note("Joining " + where(t) + " ...");
    }
    startAttempt(t, true);
    callNative("connect", [t.host, t.port, t.password || ""]);
  }

  // ---------------------------------------------------------------- party
  function clearParty() {
    if (s.partyTimer) {
      clearTimeout(s.partyTimer);
      s.partyTimer = null;
    }
  }

  function scheduleParty(delay) {
    clearParty();
    s.partyTimer = setTimeout(partyCheck, delay || (leads() ? PARTY_DELAY : PARTY_FALLBACK_DELAY));
  }

  function partyCheck() {
    s.partyTimer = null;
    if (!s.connected || s.party || s.partyOff || s.partyTries >= 3 || !(leads() || isHost())) {
      return;   // only the usual leader starts parties, or else the server's PC after a wait
    }
    if (Object.keys(s.players).length === 0) {
      return;   // alone: the next player to arrive triggers it
    }
    s.partyTries++;
    log("starting a party");
    callNative("launchParty");
    scheduleParty(15000);   // look again, in case the server didn't take it
  }

  function tryHandback() {
    if (!s.returnLeaderTo || !s.party || s.party.leader !== s.localId) {
      return;
    }
    for (var i = 0; i < s.party.ids.length; i++) {
      var id = s.party.ids[i];
      if (id !== s.localId && s.names[id] === s.returnLeaderTo) {
        note("Giving party leadership back to " + s.returnLeaderTo + ".");
        s.returnLeaderTo = null;
        callNative("changePartyLeader", [id]);
        return;
      }
    }
  }

  function leftParty() {
    s.party = null;
    s.returnLeaderTo = null;
  }

  // ---------------------------------------------------------------- what you do by hand
  st.connect = function (host, port, password) {
    s.paused = false;
    store(PAUSED_KEY, null);
    s.fatal = null;
    clearRetry();
    if (s.attempt && s.attempt.auto) {   // never two attempts at once: the game can't track both
      endAttempt();
      expectAbort();
      callNative("disconnect");
    }
    startAttempt({ host: String(host), port: port, password: password || "" }, false);
    return nat.connect.apply(st, arguments);
  };

  st.disconnect = function () {
    s.paused = true;
    store(PAUSED_KEY, "1");
    clearRetry();
    clearParty();
    endAttempt();
    return nat.disconnect.apply(st, arguments);
  };

  st.leaveParty = function () {
    s.partyOff = true;
    clearParty();
    return nat.leaveParty.apply(st, arguments);
  };

  st.changePartyLeader = function () {
    s.returnLeaderTo = null;   // your choice wins
    return nat.changePartyLeader.apply(st, arguments);
  };

  ["launchParty", "acceptPartyInvite", "createPartyInvite"].forEach(function (n) {
    st[n] = function () {
      s.partyOff = false;
      return nat[n].apply(st, arguments);
    };
  });

  // ---------------------------------------------------------------- game events
  register("enterGame", function () {
    s.inGame = true;
    if (s.paused && !s.connected && !s.pauseNoted && readTarget()) {
      s.pauseNoted = true;
      setTimeout(function () {
        note("Auto-join is paused because you disconnected. Connect by hand (F2) to turn it back on.");
      }, FIRST_JOIN_DELAY);
    }
    if (!blocked() && !s.retryTimer) {
      scheduleJoin(FIRST_JOIN_DELAY);
    }
  }, true);

  register("exitGame", function () {
    s.inGame = false;
    clearRetry();
  }, true);

  register("connect", function () {
    var a = s.attempt;
    endAttempt();
    clearRetry();
    s.connected = true;
    s.current = a ? a.target : null;
    s.retryIndex = 0;
    s.failNoted = false;
    s.partyTries = 0;
    leftParty();
    if (a && a.target) {
      settleLeader(a.target);
      saveTarget(a.target);
    }
    scheduleParty();
  }, true);

  register("disconnect", function () {
    if (s.aborts > 0 && Date.now() < s.abortUntil) {
      s.aborts--;
      return;   // the cancelled auto attempt, not the one now running
    }
    s.aborts = 0;
    var wasConnected = s.connected;
    var a = s.attempt;
    endAttempt();
    s.connected = false;
    s.current = null;
    s.players = {};
    s.names = {};
    leftParty();
    clearParty();
    if (s.paused || s.fatal) {
      return;
    }
    if (wasConnected) {
      s.retryIndex = 0;
      setTimeout(function () { note("Connection lost. Reconnecting by itself..."); }, 0);   // after the menu's own line
    } else if (a && a.auto && !s.failNoted) {
      s.failNoted = true;
      note("Can't reach " + where(a.target) + " yet. Trying again every 30 s; Disconnect in the F2 menu stops it.");
    }
    if (s.inGame && !s.retryTimer) {
      scheduleRetry();
    }
  }, true);

  register("triggerError", function (json) {
    var code = "";
    try {
      code = (JSON.parse(json) || {}).error || "";
    } catch (err) { /* not JSON */ }
    if (FATAL[code]) {
      s.fatal = code;
      clearRetry();
      note("Auto-join stopped: " + FATAL[code] + ". Connect by hand (F2) once that's fixed.");
    }
  }, true);

  register("setLocalPlayerId", function (id) {
    s.localId = id;
  }, true);

  register("playerConnected", function (id, name) {
    s.players[id] = true;
    s.names[id] = String(name);
    tryHandback();
    if (s.connected && !s.party) {
      s.partyTries = 0;
      scheduleParty();
    }
  }, true);

  register("playerDisconnected", function (id) {
    delete s.players[id];   // the name stays: a leader who dropped out is recognised by it
  }, true);

  register("partyCreated", function () {
    s.party = { ids: [s.localId], leader: s.localId };
    clearParty();
  }, true);

  register("partyInfo", function (ids, leader) {   // only sent to party members
    var prev = s.party;
    ids = Array.prototype.slice.call(ids || []);
    s.party = { ids: ids, leader: leader };
    clearParty();
    if (leader !== s.localId) {
      s.returnLeaderTo = null;
    } else if (prev && prev.leader !== s.localId && ids.indexOf(prev.leader) < 0 && s.names[prev.leader]) {
      s.returnLeaderTo = s.names[prev.leader];   // the leader left and the server picked us: hold it for them
      log("holding party leadership for " + s.returnLeaderTo);
    }
    tryHandback();
  }, true);

  register("partyLeft", function () {
    leftParty();
  }, true);

  register("partyInviteReceived", function (inviterId) {
    if (!s.connected || s.party || s.partyOff) {
      return;
    }
    setTimeout(function () {
      if (s.connected && !s.party && !s.partyOff) {
        callNative("acceptPartyInvite", [inviterId]);
      }
    }, 1500);
  }, true);

  settleLeader(readTarget());   // before this session joins anywhere else
  loadPick();
  log("loaded");
})();
