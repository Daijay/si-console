# BOM notes (Rev R5, updated 2026-11-26; trimmed 2026-12-02)

Prices in USD, to match the Fallen submission. Shipping is not included, except on the Custom PCB line. `BOM.csv` is the original funding BOM and is kept unchanged as the record.

## 2026-12-06 LEDs not fitted — LED driver dropped

The LEDs and their driver did not arrive. They are optional hardware, so they were dropped from the build rather than substituted at the last minute:

- **No LED driver and no LEDs.** The six IRLZ44N MOSFETs (and the ULN2003AN before them) only existed to light the status and button LEDs. With no LEDs, there is nothing to drive, so both are removed. The LED GPIO pins are left unconnected.
- **Buttons, kill switch and screens are unchanged.** The green approve and red reject buttons, the latching kill switch and the HDMI screens still carry the full gate. Approval, working, blocked, done and kill/frozen are shown on screen; `state.json` remains the source of truth. `SI_Console_Detailed.md` already covers a screen-only kill state.
- **Software adapts with `SI_LEDS_ENABLED=0`** (the default). The GPIO layer does not build LED objects or run the LED render thread. Set `SI_LEDS_ENABLED=1` only if the LEDs and driver are fitted later; the pin map in `docs/GPIO_PIN_MAP.md` then applies unchanged. No other flag changes.
- The trimmed BOM rows for the driver, LEDs and LED resistors are marked `0 / NOT FITTED` in `BOM_MINIMAL.csv`.

## 2026-12-03 pivot away from PiShop

The PiShop order arrives Dec 9, the travel day, so it cannot be used. `BOM_MINIMAL.csv` now sources the core from Amazon.ca instead:

- **Pi 5 8GB, PSU, active cooler, case and two micro-HDMI cables** come from the RasTech starter kit (B0D41MDVXW), replacing five PiShop rows in one order.
- **Status screen** is the Waveshare 7inch HDMI LCD (H) 1024x600 IPS (B077PLVZCX) from Amazon, replacing the PiShop 5 inch screen. It is a standard HDMI monitor; `mini.html` renders inside 1024x600 with no code change. The larger panel needs an open frame, not the case cut for a 5 inch screen.
- **Check the GaN supply** in the kit: after boot `vcgencmd get_throttled` must return `0x0`. If it reports undervoltage, switch to the official PSU when the PiShop order lands as a spare.
- If the PiShop order has not shipped, cancel it. If it has, treat it as spares. Nothing in the build depends on it.

## 2026-12-02 trimmed booth build

`BOM_MINIMAL.csv` is the list actually being built. The software does not use voice, push to talk, the language toggle, the custom PCB or screw terminals, so those parts were cut to remove delivery risk:

- **ULN2003AN replaced by six IRLZ44N logic-level MOSFETs.** Both switch the low side of each LED, and GPIO HIGH still turns the LED on. No software change is needed. `config.LED_DRIVER` labels the driver for the smoke check only.
- **Voice parts removed:** FIFINE mic, USB soundbar, PTT button, language toggle. `config.VOICE_ENABLED`, `PTT_ENABLED` and `LANG_TOGGLE_ENABLED` are off by default, so a missing part cannot stop startup. Typed intake (`python -m si_console.intake "buy XLK"`) is the input path.
- **Custom PCB replaced by perfboard** from the Amazon order; screw terminals replaced by Dupont jumper wires.
- **Keyboard/monitor/case:** the 15 inch monitor is already owned. The case is optional for the bench check.

The original BOM rows are not deleted: voice is deferred until an STT model is chosen on the bench, not cancelled. Run `python -m si_console.smoke --minimal` to check the trimmed build without network or model calls.

## Current totals

| Item | USD |
| --- | --- |
| Fundable parts and API credits, before tax | 641.67 |
| BC tax, 12% GST+PST (its own row in the CSV) | 77.00 |
| **Fundable total, with tax** | **718.67** |
| Self-funded (monitor, power brick, travel adapter), before tax | 89.70 |
| Self-funded, with tax | 100.46 |
| All-in with tax, before shipping and laser | 819.13 |

Converted from the earlier CAD prices at 1.4296 CAD per USD, rounding each unit price to 2 decimals; the Custom PCB is the quoted US$10.84. The conversion does not re-check any store price, and the Canadian store pages show CAD. 33 fundable lines (two of them qty 0) plus the tax row. Status mix before tax, from the status column of the CSV: confirmed 356.05, unconfirmed 188.77, estimated 96.85. Notes on the self-funded `REF ONLY` rows still quote CAD.

**Limits:** the team limit (about 800) and hard max (900) were set in CAD. At 1.4296 the total is about 917.33 CAD before tax and 1027.41 CAD with tax: over both the team limit and the hard max, even before tax.

Amounts in the sections below are in CAD, as recorded at the time.

## Changes on 2026-11-26

The API credits line is now DeepSeek, Zhipu and Qwen at USD 50.00 (was USD 27.98). Tax is 77.00 and the fundable total is USD 718.67 including tax (was 694.01).

## Changes on 2026-11-25

Custom PCB and its parts added (34.68 CAD), total 851.13 to 885.81. The perfboard line stays as the fallback.

## Changes on 2026-11-24 (decided by Jayden, see `docs/decisions.md`)

| Line | CAD | Status |
| --- | --- | --- |
| USB soundbar, restored | 25.99 | Confirmed price. Not modelled in the R5 CAD yet |
| Spare microSD 32GB, restored | 27.99 | Confirmed price and page |
| API credits, new | 40.00 | Estimated budget amount. Top-up pages are behind sign-in |
| Added | 93.98 | Total went from 757.15 to 851.13 |

The two restored lines were not in the git history of `BOM.csv` (the repo starts after they were cut). Model, price, store and link come from `docs/SI_Console_Detailed.md` section 2.3.

## History

| Revision | Fundable, before tax |
| --- | --- |
| R2.1 as received | 845.31 |
| R2.1 with the soundbar and spare card cut | 791.33 |
| R5: fan removed (4.19), acrylic cut from 52.98 to the 32.99 4-pack | 767.15 |
| Printed wedge line removed (10.00), R5 has no printed parts | 757.15 |
| 2026-11-24: soundbar, spare card and API credits | 851.13 |

R5 acrylic: 2 sheets needed plus 2 spare. The 2-pack at 19.99 would save 13.00 but leaves no spare. Cable ties for the tie slots, and rubber feet, are not in the BOM.

Open items: several rows are unconfirmed or estimated prices (see the status column), re-check at checkout. LED resistors are decided: green 150 ohm, white 100 ohm, blue 100 ohm, yellow 220 ohm; button LEDs use their built-in resistors (see `docs/GPIO_PIN_MAP.md`). Measure each LED on the bench.
