# Arrow buttons plan (up, left, right, down)

Status: PLAN ONLY. Nothing here is built, wired to the Pi, or tested on
real hardware. Hold the build until the core bring-up passes (see section 8).

Branch to build on: a new branch off `feat/assembly-bringup-review` (0b627b4).
Pin numbers live in `code/si_console/gpio_map.py` and stay the source of truth.

## 1. What and why

Jayden wants four arrow buttons on the console that work like a game
console D-pad, so a person can move around the screens without a
keyboard or mouse. He has about 7 spare green arcade buttons (same
uxcell 30 mm microswitch type as the approve button) and has labeled four
of them with tape: 1 = up, 2 = left, 3 = right, 4 = down.

Why buttons and not toggle switches: the toggles he has are 2-position and
latching (they stay where you flick them), so they cannot act as arrows.
Buttons spring back, so one press is one move.

## 2. What the arrows can and cannot do (honest scope)

Today the screens are read only pages. `js/live.js` polls
`GET /api/ui/state` once a second. The only interactive piece is the
Ctrl+K typed intake box. There is no approve, reject or kill route on the
screens, and that stays true.

So the arrows are for looking around, not for doing things:

- Monitor: left and right move a highlight between three panes
  (conversation, event log, result and cost). Up and down scroll the
  highlighted pane. Holding a button repeats.
- Mini screen (7 inch): no navigation in phase 1. It is a status screen.
- Arrows can NOT type. They do not replace the Ctrl+K keyboard box or voice
  (push to talk). Anyone who says "replaces the keyboard" is overselling it.
- Arrows can NOT activate, approve, reject, submit or click anything. There
  is no Enter button. This is the safety rule, not a missing feature.

Possible later phase (not in this plan): an on-screen list of preset
commands to pick with the arrows. That needs a confirm action and would
need its own safety review. Do not build it now.

## 3. Hard safety rules

1. Navigation never approves, rejects or bypasses the approval gate.
   Approve stays on the physical green button only. Default deny unchanged.
2. The kill switch always wins. While frozen (`kill_active`,
   `resume_required`, software freeze), nav input is ignored and the
   highlight is cleared.
3. While an approval is pending, nav is ignored too, so nothing can scroll
   or cover the approval card.
4. Nav is off by default. It turns on with `SI_NAV_ENABLED=1` in `.env`,
   the same pattern as `SI_PTT_ENABLED`.
5. Nav focus can never land on an approval control, and the nav code never
   calls `on_green_press`, `on_red_press` or `on_kill`.
6. A stuck or shorted nav button must not flood the system (see 6.4).
7. No change to any existing pin, and no change to the HAT PCB.

## 4. Hardware

### 4.1 Parts (all on hand)

- 4 green uxcell 30 mm arcade buttons, labeled 1 up, 2 left, 3 right, 4 down.
- Jumper wires, M-F type, cut in half (the same method used for the green
  button and the kill switch). Each button needs 2 wires.
- The breadboard ground strip (the hole column next to the blue line).
- Tape. No resistors and no MOSFETs: inputs use the Pi's internal pull-up.

### 4.2 How each button is wired

An arcade button is a plain switch with two flat metal tabs. No polarity.
Each button needs exactly two wires:

1. Ground side: one tab to the common ground (breadboard blue strip).
2. Signal side: the other tab to that button's own Pi pin.

Press closes the switch, pulls the pin to ground. The code reads that as
"pressed" (active low, internal pull-up, same as the green button).

Never connect a nav button to a 5V pin. Only to ground and its GPIO.

### 4.3 Proposed pins (confirm in code before wiring)

| Button | Direction | GPIO (BCM) | Physical pin |
|---|---|---|---|
| 1 | up | GPIO12 | 32 |
| 2 | left | GPIO16 | 36 |
| 3 | right | GPIO25 | 22 |
| 4 | down | GPIO4 | 7 |

Checked against the repo: none of these four is used in `gpio_map.py`, the
docs, the code or the tests. GPIO26 (pin 37) is deliberately avoided
because `gpio_map.py` says "free, do not wire it". The build session must
re-verify before locking these and write them into `gpio_map.py` and
`docs/GPIO_PIN_MAP.md` with the physical pin number comments that
`pcb/check_nets.py` expects.

### 4.4 Physical layout on the console

- Put the four arrows in their own group, away from approve and reject.
  Same-looking green buttons next to approve is how someone hits approve
  by accident during a demo.
- Keep the tape labels on until the real panel has printed or engraved
  labels.

### 4.5 What can be done before the code exists

Safe now (does not depend on pins): tape and label (done), cut jumpers in
half, strip about 8 mm per cut end, wrap the ground-side wire onto one tab
of each button and tape it, push the ground-side wire into the blue strip.

Wait for the code: the signal-side pin choice. Wire the signal side only
after `gpio_map.py` is merged with the final pins, then plug the socket end
on the Pi with the Pi powered off.

## 5. Software design

Everything stays inside the existing process. `gpio_layer.py` already runs
inside the bridge process (started from the bridge lifespan), so a shared
in-memory queue is enough. No new service.

### 5.1 Pieces

- `gpio_map.py`: add `NAV_UP`, `NAV_LEFT`, `NAV_RIGHT`, `NAV_DOWN` with
  physical pin comments. Add timing constants for repeat.
- `config.py`: `NAV_ENABLED` from `SI_NAV_ENABLED`, same parsing as
  `PTT_ENABLED`. Add the line to `.env.example`.
- `si_console/nav.py` (new): a small thread-safe ring buffer of nav events
  (max 64). Each event has an increasing `seq`, a `dir` (up, left, right,
  down) and a timestamp. Pure Python, no gpiozero.
- `gpio_layer.py`: when `NAV_ENABLED`, create four buttons through the
  existing `make_button` (works with FakeGPIO and RealGPIO). On press: if
  not frozen and no approval pending, push one event and arm repeat. On
  release: stop repeat.
- `bridge.py`: new read only route `GET /api/ui/nav?after=<seq>`, loopback
  only, no token, returns `{"seq": N, "events": [...]}`. It has no side
  effects and no approve, reject or kill semantics.
- `dashboard/mockups/js/nav.js` (new), loaded after `live.js` on the
  monitor page only: polls the nav route every 150 ms, moves the pane
  highlight, scrolls the pane. Skips any element that is an approval
  control. Respects frozen and approval states from the snapshot.
- Diagnostics: `bringup_gpio.py --nav` and `parts.py` rows for the four
  buttons. They show SKIPPED ("not testable here") when nav is disabled,
  never a fake PASS.

### 5.2 Why polling and not key presses

Fake key presses (xdotool and the like) depend on X11, and X11 is still
unverified on this Pi. Events through the bridge work on X11 and Wayland.
`docs/UI_SPEC.md` proposes a server-sent events route for later; polling at
150 ms on loopback is simpler and good enough here.

### 5.3 Event contract

`GET /api/ui/nav?after=12` returns events with `seq` greater than 12.
If the client's `after` is bigger than the server's current `seq` (the
bridge restarted), the client resyncs to the current `seq` and does not
replay old events. The UI drops any event older than 1 second.

### 5.4 Repeat and stuck-button rules

- One press gives one event immediately.
- Holding repeats after a 400 ms delay, then every 120 ms.
- If a button stays pressed longer than 5 seconds, repeat stops and that
  button is ignored until it is released (covers a shorted wire).
- Debounce 0.05 s, the same as the other buttons.
- A broken wire reads as not pressed: nav goes quiet. That is acceptable
  because nav is not a safety function. The kill switch design is
  unchanged and still fails safe.

### 5.5 Gating

Nav events are not created at all while `kill_active`,
`resume_required`, software freeze or `approval_pending` is set in state.
The UI also ignores nav when its own snapshot says approval, frozen or
api-down, as a second layer.

## 6. Tests (FakeGPIO, no Pi)

- One press gives exactly one event; bounce gives one event.
- Hold repeats at the set rate and stops on release.
- Stuck button over 5 s stops repeating.
- Frozen, resume required, software freeze: no events.
- Approval pending: no events.
- `SI_NAV_ENABLED` unset: no buttons created, route returns empty.
- The nav code path never calls the green, red or kill handlers (assert on
  the handlers).
- Route is loopback only (403 otherwise).
- UI check: the focus list never contains an approval control id.
- All 706 existing tests still pass. `python pcb/check_nets.py` and
  `python code/tools/check_ui_ids.py` still pass.

## 7. Bench test on the real Pi (after the core passes)

1. Pi off. Plug the four signal wires on their pins. Grounds on the strip.
2. Boot, set `SI_NAV_ENABLED=1`, restart the bridge.
3. `python deploy/bringup_gpio.py --nav` and press each button: each shows
   its own direction once.
4. Open the monitor page. Left and right move the highlight, up and down
   scroll. Hold repeats.
5. Trigger an approval: arrows do nothing. Press the kill switch: arrows do
   nothing. Resume: arrows work again.
6. Record results in the part failure log in `docs/ASSEMBLY_DAY.md` step 8.

## 8. Order and cut line

1. Core first: runbook steps 1 to 7 (power, screens, wiring, audio, GPIO
   smoke, STT, services and demo). Nav waits until at least step 5 passes.
2. Tonight (Dec 6), no Pi needed: ground-side wires and labels on the four
   buttons.
3. After core passes: build the code on its own branch, verified bundle,
   no GitHub writes from the build session.
4. Then wire the signal sides and run the bench test.
5. Cut line: if the core is not passing by the evening of Dec 8, drop nav.
   The Dec 9 demo script (`docs/DEMO_DEC9.md`) does not use arrows, so
   nothing in the demo depends on this.

## 9. What stays unproven until it runs on the real Pi

- The four pins read correctly with real buttons and real wiring.
- Debounce and hold repeat feel right on real switches.
- The 150 ms poll feels responsive on the Pi 5 in Chromium kiosk.
- The monitor highlight is readable at distance.
- Nothing about this has been run on hardware.

## 10. Open decisions (Jayden)

- Confirm the four pins in 4.3 (the build session will re-check).
- Monitor only in phase 1, or also something on the mini screen.
- Final physical spot for the arrow group on the console.

## 11. Prompt for the build session (use only after the core passes)

```
Add an optional 4-button arrow navigation input to SI Console. Work on a new branch off feat/assembly-bringup-review. Read docs/NAV_BUTTONS_PLAN.md, docs/GPIO_PIN_MAP.md and code/si_console/gpio_map.py first. gpio_map.py stays the source of truth: do not change any existing pin and do not edit the HAT PCB.

Follow docs/NAV_BUTTONS_PLAN.md sections 3, 5 and 6 exactly:
- Four momentary arcade buttons (up, left, right, down), GPIO to ground, active low, internal pull-up, debounced, wired like the green approve button.
- Re-verify the four proposed pins (GPIO12, GPIO16, GPIO25, GPIO4) are unused everywhere, then add them to gpio_map.py with physical pin comments and to docs/GPIO_PIN_MAP.md. Do not use GPIO26.
- New si_console/nav.py ring buffer, binding in gpio_layer.py through the existing make_button so FakeGPIO and RealGPIO both work, read only route GET /api/ui/nav?after=SEQ (loopback only), and dashboard/mockups/js/nav.js for the monitor page only.
- Nav only moves a highlight between panes and scrolls. It cannot activate, approve, reject, submit or click anything. There is no Enter. It never calls the green, red or kill handlers.
- Ignore nav while frozen, resume required, software freeze or approval pending. Off by default, enabled with SI_NAV_ENABLED=1 (add to .env.example).
- Hold repeat: 400 ms delay then every 120 ms. A button held over 5 s stops repeating until released.
- Add the nav inputs to bringup_gpio.py (--nav) and parts.py as optional checks that SKIP with "not testable here" when disabled.
- Tests with FakeGPIO as listed in section 6. All 706 existing tests must still pass, plus python pcb/check_nets.py and python code/tools/check_ui_ids.py.
- No AI name or attribution in commits, files or comments. No em dashes in text you write.

Deliver a verified bundle and make no GitHub writes. Report what the tests prove and what stays unproven until it runs on the real Pi.
```