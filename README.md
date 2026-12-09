# SI Console

SI Console stands for Super Intelligence Console. It is a physical console optimized for agentic orchestration. There is a push to talk mic, a language toggle, LEDs, a 5 inch status screen and a monitor dashboard. This hardware project showcases the physical process of agentic orchestration, being something physical, not just something that lives in your computer.

![Hero render](docs/images/render_hero_R5.png)

## How to use it
Press and hold the push to talk button and speak. The agents work, the LEDs show which agent is active, and the 5 inch screen shows status. Risky actions wait for you to press the green button. The red button rejects. The kill switch freezes everything. The toggle switches between English and Chinese.

## Why I made it
Both of us have worked using a bajillion harnesses, claude, qwen, kimi, opencode, freebuff, orca, antigravity, but none of them really gave us what we wanted, a full dashboard for agents with the hardware optimized for it. So we built SI Console. 
The bigger reason is safety. Most agents live in a window on your computer, and if something goes wrong, the same software that's running away has to be the thing that stops it. A software approve button has that problem, if the agent or a prompt injection controls the software it can press the button itself. So approval lives on a real button on its own wire, nothing in the software can press it. The kill switch is a latching switch on its own pin, and the orchestrator stops everything when it is flipped. Right now that stop is read by software, so we want to wire it in series with the green button so approval is physically impossible while the kill switch is engaged. It also makes the demo physical, a visitor can press the big green button themselves. For low-risk actions like read-only searches, the plan is approve on the touchscreen, so risky things need the real button and safe things stay fast. This is my first hardware project.

## Design
![Exploded view](docs/images/render_exploded_R5.png)
![Wiring diagram](blueprints/R5/wiring_diagram_R5.png)

- Raspberry Pi 5 8GB, ULN2003 driver for the LEDs, GPIO buttons, 5 inch HDMI status screen, MSI portable monitor
- Open frame on clear laser-cut acrylic, 2 sheets. The circuit is on a custom PCB, with perfboard as a backup.
- Pin map: docs/GPIO_PIN_MAP.md
![PCB](docs/images/pcb_3d.png)
![Schematic](docs/images/schematic.png)
- PCB source: pcb/

## Files
- CAD assembly (STEP): blueprints/R5/si_console_assembly_R5.step
- Per-part STEP files: blueprints/R5/step/
- Fusion source: [Fusion archive (R5)](cad/si_console_R5.f3d)
- Firmware and agent code: code/
- BOM with links: bom/BOM.csv (about USD 719 including tax, the main monitor was bought by me and is not in the fundable total)

## Team
- Jayden: system, hardware, CAD, integration
- Christopher: software architecture, agentic orchestration/organization

## How I used AI
I came up with the idea and made the main decisions: the hardware, the open-frame design, and what to cut or add to stay on budget. I used AI for brainstorming, looking up part specs and prices, and coding agents to generate first versions of the CAD scripts, wiring diagram, code and tests. I then reviewed what came out and decided what to change, keep or throw away. For example, I scrapped the boxed case because it hid the electronics.

## What's next
We have assembled the project and now need tickets to SZ! Then Maker Faire Shenzhen, December 11 to 14.

