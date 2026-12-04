/* Node smoke test for js/live.js. No browser, no network: it loads the
   real strings and fixtures, feeds a live snapshot through the adapter
   and checks that the approval command survives to the render state.
   Run from code/: node dashboard/mockups/js/test-live.js
*/
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const here = __dirname;
const read = (f) => fs.readFileSync(path.join(here, f), "utf8");

const ctx = {
  console,
  window: {},
  document: { body: { dataset: {} }, documentElement: {} },
  location: { search: "" },
  fetch: async () => ({ ok: true, status: 200, json: async () => snapshot }),
  setInterval: () => 0,
  Date,
  URLSearchParams,
  JSON,
  Object,
  Number,
  Error,
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(read("strings.js"), ctx);
vm.runInContext(read("fixtures.js"), ctx);
vm.runInContext(`window.UI = { lang: "en", state: "ready", paint() {} };`, ctx);
// common.js defines UI.h / UI.t but calls UI.start at load time. Stub it.
vm.runInContext(`UI.start = (render) => { captured = render; };`, ctx);
vm.runInContext(read("common.js"), ctx);

const snapshot = {
  console_state: "ui_w_waiting",
  round: 2,
  max_rounds: 3,
  mode: "booth",
  replay: "2022",
  lang: "en",
  agents: { coord: "done", a1: "done", a2: "working", guard: "done" },
  kill_active: false,
  resume_required: false,
  software_freeze: false,
  approval: {
    task_id: "order-001",
    agent: "a2",
    risk: "high",
    action: { id: "ui_act_buy", params: { ticker: "XLK", amount: 2000 } },
    command: "update_task_status(order-001, done)",
    checks: [["ui_chk_human", true]],
    verdict: "ui_guard_pass",
    expires_at: "2026-11-28T12:00:00+00:00",
    secondsLeft: 96,
    timeout: 120,
    reject_proposed: false,
  },
  cost: { usd: 0.04, cap: 5, calls: 11 },
  judge: null,
  faults: { net: false, mic: false, models: false, vault: false, cost_cap: false },
  said: "",
};

vm.runInContext(read("live.js"), ctx);

setImmediate(() => {
  // Render the live state through the real mini renderer and check that
  // the exact command lands in the markup, escaped and verbatim.
  // common.js replaced the stub with the real UI.start; put it back
  // so mini.js hands us its renderer without touching the DOM.
  vm.runInContext(`UI.start = (render) => { captured = render; };`, ctx);
  vm.runInContext(read("mini.js"), ctx);
  const html = vm.runInContext(`captured(window.STATES.live, 0)`, ctx);
  const live = ctx.window.STATES.live;
  const fail = (msg) => {
    console.error("FAIL:", msg);
    process.exit(1);
  };
  if (!live) fail("no live snapshot");
  if (live.layout !== "approval") fail("layout is not approval");
  if (live.approval.command !== snapshot.approval.command)
    fail("approval command was lost");
  if (live.approval.secondsLeft !== 96) fail("secondsLeft was lost");
  if (ctx.window.UI.state !== "live") fail("UI did not switch to live");
  if (!html.includes("update_task_status(order-001, done)"))
    fail("exact command is missing from the rendered approval screen");
  console.log(
    "live adapter OK: command, countdown and layout reached the rendered screen"
  );

  // Second pass: a judge object with entropy must survive the adapter
  // and render on the monitor. This is the seam between the telemetry
  // work and the UI work, and no Python test covers the browser side.
  snapshot.approval = null;
  snapshot.judge = {
    score: 0.91, tier: "jev", entropy_norm: 0.42,
    entropy_bits: 0.5, probability_count: 2,
  };
  // Drive the adapter's poll directly: the real timer is a no-op in
  // this Node context, so call the fetch handler again via a second
  // load of live.js against the updated snapshot.
  vm.runInContext(read("live.js"), ctx);
  setImmediate(() => {
    const live2 = ctx.window.STATES.live;
    if (!live2.judge || live2.judge.entropy_norm !== 0.42)
      fail("judge entropy was lost in the live adapter");
    vm.runInContext(`UI.start = (render) => { captured2 = render; };`, ctx);
    vm.runInContext(read("monitor.js"), ctx);
    const monitorHtml = vm.runInContext(`captured2(window.STATES.live, 0)`, ctx);
    if (!monitorHtml.includes("Choice uncertainty: 42%"))
      fail("judge entropy is missing from the rendered monitor");
    console.log("monitor render OK: judge entropy reached the screen");

    // Third pass: a recorded run shows the replay banner and word.
    snapshot.judge = null;
    snapshot.mode = "replay";
    snapshot.replay = "2022";
    snapshot.banner = "ui_f_replay";
    snapshot.console_state = "ui_w_done";
    vm.runInContext(read("live.js"), ctx);
    setImmediate(() => {
      const replayLive = ctx.window.STATES.live;
      if (!replayLive.banner || replayLive.banner !== "ui_f_replay")
        fail("replay banner was lost in the live adapter");
      if (replayLive.word !== "ui_w_done")
        fail("recorded word was lost in the live adapter");
      vm.runInContext(`UI.start = (render) => { captured3 = render; };`, ctx);
      vm.runInContext(read("mini.js"), ctx);
      const replayHtml = vm.runInContext(`captured3(window.STATES.live, 0)`, ctx);
      if (!replayHtml.includes("This is a recorded run"))
        fail("replay banner is missing from the rendered mini screen");
      console.log("replay render OK: banner and recorded word reached the screen");

      // Fourth pass: a heard text reaches the monitor transcript as a
      // "you" message, and the word is VOICE OFF when STT is down.
      snapshot.judge = null;
      snapshot.mode = "booth";
      snapshot.replay = "";
      snapshot.banner = "";
      snapshot.console_state = "ui_w_novoice";
      snapshot.said = "buy XLK";
      vm.runInContext(read("live.js"), ctx);
      setImmediate(() => {
        const voiceLive = ctx.window.STATES.live;
        if (voiceLive.word !== "ui_w_novoice")
          fail("VOICE OFF word was lost in the live adapter");
        if (voiceLive.said !== "buy XLK")
          fail("heard text was lost in the live adapter");
        const said = (voiceLive.transcript || []).filter(
          (m) => m.who === "you" && m.said && m.said.en === "buy XLK"
        );
        if (said.length !== 1)
          fail("heard text is missing from the monitor transcript");
        vm.runInContext(`UI.start = (render) => { captured4 = render; };`, ctx);
        vm.runInContext(read("monitor.js"), ctx);
        const monitorVoiceHtml = vm.runInContext(`captured4(window.STATES.live, 0)`, ctx);
        if (!monitorVoiceHtml.includes("buy XLK"))
          fail("heard text is missing from the rendered monitor");
        if (!monitorVoiceHtml.includes("VOICE OFF"))
          fail("VOICE OFF is missing from the rendered monitor");
        console.log("voice render OK: heard text and VOICE OFF reached the screen");

        // Fifth pass: a sim checkpoint reaches the monitor as
        // checkpoint, proposed move, confidence and approval state,
        // and the mini approval line states the weight, not dollars.
        snapshot.console_state = "ui_w_waiting";
        snapshot.said = "";
        snapshot.mode = "sim";
        snapshot.replay = "2023-06-30";
        snapshot.approval = {
          task_id: "sim-2023-06-30",
          agent: "a2",
          risk: "high",
          action: { id: "ui_act_sim_buy", params: { ticker: "XLK", pct: "67%" } },
          command: 'run_python(script="sector_rules", date="2023-06-30")',
          why: { id: "ui_why_rank", params: { ticker: "XLK", months: 12 } },
          checks: [["ui_chk_human", true]],
          verdict: "ui_guard_pass",
          expires_at: "2026-11-28T12:00:00+00:00",
          secondsLeft: 96,
          timeout: 120,
          reject_proposed: false,
        };
        snapshot.judge = { score: 0.86, tier: "stand-in" };
        snapshot.sector = {
          checkpoint: "2023-06-30",
          source: "sector_rules",
          proposal: "Paper simulation 2023-06-30 (sector_rules rules). Target: XLK 34%, XLV 33%, XLY 33%.",
          ticker: "XLK",
          invested: 0.67,
          confidence: 0.86,
          approval: "pending",
        };
        vm.runInContext(read("live.js"), ctx);
        setImmediate(() => {
          const simLive = ctx.window.STATES.live;
          if (!simLive.sector || simLive.sector.checkpoint !== "2023-06-30")
            fail("sector checkpoint was lost in the live adapter");
          if (simLive.sector.approval !== "pending")
            fail("sector approval state was lost in the live adapter");
          vm.runInContext(`UI.start = (render) => { captured5 = render; };`, ctx);
          vm.runInContext(read("monitor.js"), ctx);
          const simMonitorHtml = vm.runInContext(`captured5(window.STATES.live, 0)`, ctx);
          for (const want of [
            "Sector rotation checkpoint",
            "Checkpoint 2023-06-30",
            "Rules: sector_rules",
            "Target: XLK 34%",
            "Confidence 86%",
            "Waiting for green or red",
            "Move 67% of the paper portfolio into XLK",
            "XLK ranks first on price over 12 months.",
          ]) {
            if (!simMonitorHtml.includes(want))
              fail("sector panel is missing from the rendered monitor: " + want);
          }
          vm.runInContext(`UI.start = (render) => { captured5m = render; };`, ctx);
          vm.runInContext(read("mini.js"), ctx);
          const simMiniHtml = vm.runInContext(`captured5m(window.STATES.live, 0)`, ctx);
          if (!simMiniHtml.includes("Move 67% of the paper portfolio into XLK"))
            fail("sim weight action is missing from the rendered mini approval");
          console.log("sector render OK: checkpoint, move, confidence and approval reached both screens");

          // Sixth pass: kill and resume take over the live screens,
          // and a vault fault takes over instead of the dashboard.
          snapshot.approval = null;
          snapshot.sector = null;
          snapshot.judge = null;
          snapshot.kill_active = true;
          snapshot.console_state = "ui_w_frozen";
          vm.runInContext(read("live.js"), ctx);
          setImmediate(() => {
            if (ctx.window.STATES.live.layout !== "frozen")
              fail("kill did not switch the live layout to frozen");
            snapshot.kill_active = false;
            snapshot.resume_required = true;
            snapshot.console_state = "ui_w_still_frozen";
            vm.runInContext(read("live.js"), ctx);
            setImmediate(() => {
              if (ctx.window.STATES.live.layout !== "resume")
                fail("resume_required did not switch the live layout to resume");
              snapshot.resume_required = false;
              snapshot.faults = { net: false, mic: false, models: false, vault: true, cost_cap: false };
              snapshot.console_state = "ui_w_offline";
              vm.runInContext(read("live.js"), ctx);
              setImmediate(() => {
                const faultLive = ctx.window.STATES.live;
                if (faultLive.layout !== "fault" || faultLive.fault !== "vault")
                  fail("vault fault did not switch the live layout to fault");
                console.log("takeover render OK: frozen, resume and vault fault layouts reached the live screens");
              });
            });
          });
        });
      });
    });
  });
});
