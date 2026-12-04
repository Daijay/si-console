/* Live adapter. Maps GET /api/ui/state into the same snapshot shape the
   mockups already render. Included only by mini.html and monitor.html;
   the frozen ?state=... pages keep using fixtures.js for review.
   Fail safe: any bad reply shows api-down, never a stale screen. */
(function () {
  if (!window.UI || !window.STATES) return;

  const DEFAULTS = window.STATES["ready"];
  const APPROVAL_BASE = window.STATES["approval"] || {};
  const OFFLINE = window.STATES["api-down"];

  /* Heard speech, newest last. The snapshot carries the latest heard
     text in s.said; the monitor's transcript shows it as a "you"
     message. Dedupe by text, so a poll every second does not repeat
     the same line, and cap the list so a long booth does not grow it
     forever. The mini screen has no transcript panel; it shows the
     word (VOICE OFF when STT is down) instead. */
  const heard = [];

  /* The snapshot uses string ids, not sentences. UI.t resolves them.
     An unknown id must never be painted as a raw id: fall back to
     the offline screen instead. */
  const safe = (id) => {
    const langs = ["en", "zh"];
    return langs.every((l) => window.STRINGS[l] && window.STRINGS[l][id]);
  };

  function map(s) {
    if (!s || typeof s !== "object") throw new Error("bad snapshot");
    if (!safe(s.console_state)) throw new Error("bad console_state");
    const out = Object.assign({}, DEFAULTS, {
      layout: "status",
      word: s.console_state,
      round: Number(s.round) || 0,
      max: Number(s.max_rounds) || 3,
      mode: s.mode,
      replay: s.replay || "",
      banner: s.banner || "",
      sub: s.sub || "",
      subParams: s.subParams || {},
      dots: !!s.dots,
      agents: s.agents || DEFAULTS.agents,
      cost: s.cost || DEFAULTS.cost,
      judge: s.judge || null,
      sector: s.sector || null,
      said: s.said || "",
    });

    if (s.kill_active) out.word = "ui_w_frozen";
    else if (s.resume_required) out.word = "ui_w_still_frozen";
    else if (s.faults && s.faults.vault) out.word = "ui_w_offline";

    if (s.approval && !s.kill_active && !s.resume_required) {
      const a = s.approval;
      out.layout = "approval";
      out.word = "ui_w_waiting";
      out.approval = Object.assign({}, APPROVAL_BASE.approval || {}, {
        task_id: a.task_id,
        agent: a.agent,
        risk: a.risk,
        // The renderers call h(a.action, a.params): action must be the
        // string id, with its parameters alongside. The API's nested
        // {id, params} shape is unpacked here.
        action: (a.action && a.action.id) || "ui_act_buy",
        params: (a.action && a.action.params) || {},
        command: a.command || "",
        // Same unpacking as action: the API sends why as {id, params}
        // and the renderers take a string id. Passing the object
        // through would crash UI.t on the monitor approval card.
        why: (a.why && a.why.id) || "ui_why_rank",
        whyParams: (a.why && a.why.params) || {},
        checks: a.checks || [],
        verdict: a.verdict || "ui_guard_pass",
        secondsLeft: Number(a.secondsLeft) || 0,
        timeout: Number(a.timeout) || 120,
        reject_proposed: !!a.reject_proposed,
      });
      if (Number(a.secondsLeft) <= 20) out.word = "ui_w_expired";
    }

    if (s.outcome && s.outcome.id) out.outcome = s.outcome;
    /* Takeovers: the live path used to keep the dashboard layout
       with a frozen word, so the kill and fault screens in the
       mockups never appeared on the real console. Kill wins over
       approval (the approval block above already skips it). */
    if (s.kill_active) { out.layout = "frozen"; out.word = "ui_w_frozen"; }
    else if (s.resume_required) { out.layout = "resume"; out.word = "ui_w_still_frozen"; }
    else if (s.faults && s.faults.vault) { out.layout = "fault"; out.fault = "vault"; out.word = "ui_w_offline"; }
    else if (s.faults && s.faults.cost_cap) { out.layout = "fault"; out.fault = "cost"; out.word = "ui_w_stopped"; }

    /* The monitor transcript shows what the visitor said. Append a
       "you" entry when a new heard text arrives; the said text is
       raw speech, so it goes in both languages verbatim. */
    if (s.said && (heard.length === 0 || heard[heard.length - 1].text !== s.said)) {
      const now = new Date();
      const time = [now.getHours(), now.getMinutes(), now.getSeconds()]
        .map((n) => String(n).padStart(2, "0"))
        .join(":");
      heard.push({ text: s.said, time });
      if (heard.length > 5) heard.shift();
    }
    if (heard.length > 0) {
      out.transcript = (DEFAULTS.transcript || []).concat(
        heard.map((h) => ({ who: "you", time: h.time, said: { en: h.text, zh: h.text } }))
      );
    }
    return out;
  }

  let lastOk = 0;
  let lastState = "";
  async function tick() {
    try {
      const response = await fetch("/api/ui/state", { cache: "no-store" });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const snapshot = await response.json();
      const mapped = map(snapshot);
      lastOk = Date.now();
      window.STATES["live"] = mapped;
      window.UI.lang = snapshot.lang === "zh" ? "zh" : "en";
      if (window.UI.state !== "live") window.UI.state = "live";
      lastState = JSON.stringify(snapshot);
    } catch (err) {
      console.warn("ui snapshot:", err);
      /* Three missed polls (3 s) and the screen goes offline. A single
         hiccup must not cover an approval with a fault screen. */
      if (Date.now() - lastOk > 3000 || !lastState) {
        window.UI.state = "api-down";
      }
    }
    if (window.UI.paint) window.UI.paint();
  }

  /* Ctrl+K opens a typed intake box. It queues a task only: there is
     no approve, reject or kill route on the screens. */
  function openIntake() {
    if (!document.createElement || !document.body || !document.body.appendChild) return;
    let box = document.getElementById ? document.getElementById("intake") : null;
    if (!box) {
      box = document.createElement("div");
      box.id = "intake";
      box.style.cssText = "position:fixed;inset:auto 0 0 0;z-index:99;background:#111;" +
        "color:#eee;padding:12px;font:20px sans-serif;display:flex;gap:8px";
      const input = document.createElement("input");
      input.id = "intake-text";
      input.placeholder = "buy XLK / sell XLK";
      input.style.cssText = "flex:1;font:20px sans-serif;padding:6px";
      const send = document.createElement("button");
      send.textContent = "Queue";
      send.style.cssText = "font:20px sans-serif;padding:6px 14px";
      const status = document.createElement("span");
      status.id = "intake-status";
      const submit = async () => {
        try {
          const res = await fetch("/api/ui/intake", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text: input.value }),
          });
          const data = await res.json();
          status.textContent = data.status === "queued" ? "Queued" : (data.note || data.status);
        } catch (err) {
          status.textContent = "Offline";
        }
        input.value = "";
      };
      send.addEventListener ? send.addEventListener("click", submit) : null;
      input.addEventListener
        ? input.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); })
        : null;
      box.appendChild(input);
      box.appendChild(send);
      box.appendChild(status);
      document.body.appendChild(box);
    }
    const field = document.getElementById("intake-text");
    if (field && field.focus) field.focus();
  }
  document.addEventListener
    ? document.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && String(e.key).toLowerCase() === "k") {
          e.preventDefault();
          openIntake();
        }
      })
    : null;

  window.UI.state = "live";
  tick();
  setInterval(tick, 1000);
})();
