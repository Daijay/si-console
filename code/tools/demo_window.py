# Native demo window: three columns, one per orchestrator.
# Each column streams that orchestrator's live work: model calls,
# GUARD checks, tool writes, file sizes and final status. No browser
# control panel, no tabs, no hidden panes.
"""Three-column native window for the three live orchestrators."""

from __future__ import annotations

import json
import subprocess
import sys
import tkinter as tk
import tkinter.ttk as ttk
from pathlib import Path

from PIL import Image, ImageDraw, ImageTk

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import demo_engine  # noqa: E402
import demo_orchestrators as d  # noqa: E402

CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
BG = "#0e1013"
PANEL = "#141822"
INK = "#f4f6f8"
DIM = "#bcc4cf"
GREEN = "#3ddc84"
RED = "#c4151c"
BLUE = "#5aa9ff"
AMBER = "#ffd23f"
PURPLE = "#b9a2ff"

STRINGS_PATH = d.CODE / "dashboard" / "strings.json"
try:
    STRINGS = json.loads(STRINGS_PATH.read_text(encoding="utf-8"))
except Exception:
    STRINGS = {"en": {}, "zh": {}}

KIND_COLOUR = {
    "model": BLUE, "guard": GREEN, "tool": AMBER, "file": DIM,
    "done": GREEN, "error": RED, "warn": RED, "result": GREEN,
    "system": PURPLE, "prompt": PURPLE, "task": BLUE, "run": DIM,
    "out": DIM, "agent": BLUE,
    "worker:BUILDER": BLUE, "worker:QA": RED, "worker:UI": PURPLE,
    "orch": BLUE,
}


class Column:
    """One orchestrator's live detail pane."""

    def __init__(self, parent: tk.Frame, pane: str):
        self.pane = pane
        self.last_seq = 0
        self.frame = tk.Frame(parent, bg=BG)
        self.header = tk.Label(
            self.frame, text=f"PANE {pane} — IDLE", fg=BLUE, bg=PANEL,
            font=("Consolas", 14, "bold"), anchor="w", padx=10, pady=8,
        )
        self.header.pack(fill="x")
        self.detail = tk.Label(
            self.frame, text="waiting for demo…", fg=DIM, bg=BG,
            font=("Consolas", 9), anchor="w", justify="left", padx=10,
        )
        self.detail.pack(fill="x")
        # Dynamic quadrants: the orchestrator plus whichever subagents
        # it actually deploys. Roles are free-form; a new quadrant is
        # created when a worker first reports.
        self.grid = tk.Frame(self.frame, bg=BG)
        self.grid.pack(fill="both", expand=True, padx=6, pady=6)
        self.tabs = {}
        self.tab_labels = {}
        self.worker_models = {}
        self._add_quadrant("ORCHESTRATOR")
        self.text = self.tabs["ORCHESTRATOR"]
        self.open_button = tk.Button(
            self.frame, text=f"Open app {pane}", font=("Consolas", 9),
            command=self.open_app,
        )
        self.open_button.pack(anchor="w", padx=10, pady=6)

    def _add_quadrant(self, name: str) -> None:
        if name in self.tabs:
            return
        index = len(self.tabs)
        row, col = divmod(index, 2)
        self.grid.rowconfigure(row, weight=1, uniform="quad")
        self.grid.columnconfigure(col, weight=1, uniform="quad")
        cell = tk.Frame(self.grid, bg=PANEL)
        cell.grid(row=row, column=col, sticky="nsew", padx=2, pady=2)
        label = tk.Label(cell, text=name, fg=DIM, bg=PANEL,
                         font=("Consolas", 7, "bold"), anchor="w")
        label.pack(fill="x", padx=4)
        text = tk.Text(
            cell, bg=BG, fg=INK, insertbackground=GREEN,
            font=("Consolas", 7), wrap="word", borderwidth=0, height=5,
        )
        text.pack(fill="both", expand=True)
        for kind, colour in KIND_COLOUR.items():
            text.tag_config(kind, foreground=colour)
        text.tag_config(f"worker:{name}", foreground=BLUE)
        self.tabs[name] = text
        self.tab_labels[name] = label

    def reset_logs(self) -> None:
        self.grid.destroy()
        self.grid = tk.Frame(self.frame, bg=BG)
        self.grid.pack(fill="both", expand=True, padx=6, pady=6,
                       before=self.open_button)
        self.tabs = {}
        self.tab_labels = {}
        self.worker_models = {}
        self._add_quadrant("ORCHESTRATOR")
        self.text = self.tabs["ORCHESTRATOR"]
        self.last_seq = 0

    def open_app(self) -> None:
        spec = d.PANES.get(self.pane)
        if not spec:
            return
        app = d.DEMO / "apps" / spec["app"] / "index.html"
        if not app.is_file():
            return
        if CHROME.is_file():
            subprocess.Popen(
                [str(CHROME), f"--app={app.as_uri()}", "--window-size=520,760"]
            )
        else:
            subprocess.Popen(["start", "", str(app)], shell=True)

    def add(self, entry: dict) -> None:
        seq = int(entry.get("seq") or 0)
        if seq <= self.last_seq:
            return
        self.last_seq = seq
        kind = entry.get("kind", "out")
        stamp = entry.get("t", "--:--:--")
        text = entry.get("text", "")
        line = f"{stamp}  {kind:<14} {text}\n"
        self.text.insert("end", line, kind)
        self.text.see("end")
        model = entry.get("model", "")
        if kind == "orch" and model:
            self.tab_labels["ORCHESTRATOR"].configure(
                text=f"ORCHESTRATOR · {model}", fg=BLUE
            )
        if kind.startswith("worker:"):
            role = kind.split(":", 1)[1]
            self._add_quadrant(role)
            tab = self.tabs.get(role)
            if tab is not None:
                tab.insert("end", line, kind)
                tab.see("end")
            if model:
                self.worker_models[role] = model
                self.tab_labels[role].configure(
                    text=f"{role} · {model}",
                    fg=KIND_COLOUR.get(kind, BLUE),
                )

    def render(self, snap: dict) -> None:
        data = (snap.get("consoles") or {}).get(self.pane, {}) or {}
        app = (snap.get("apps") or {}).get(f"pane-{self.pane.lower()}", {}) or {}
        usage = app.get("usage") or {}
        theme = (app.get("theme") or {}).get("name", "waiting")
        qa = app.get("qa") or {}
        qa_text = "QA pass" if qa.get("pass") else ("QA findings" if qa else "QA pending")
        state = data.get("machine_state") or app.get("machine_state") or "IDLE"
        self.header.configure(text=f"PANE {self.pane} — {state}")
        self.detail.configure(
            text=f"{theme} · {usage.get('calls', 0)} calls · "
                 f"${float(usage.get('cost_usd') or 0):.4f} · {qa_text}"
        )


class PreviewPanel:
    """Bottom-half live visual: the actual generated app, refreshed as
    the orchestrator writes it. No browser tab; screenshots are rendered
    into the native window."""

    def __init__(self, parent: tk.Frame, pane: str):
        self.pane = pane
        self.spec = d.PANES[pane]
        self.app = d.DEMO / "apps" / self.spec["app"]
        self.shot = d.DEMO / "previews" / f"pane-{pane.lower()}.png"
        self.shot.parent.mkdir(parents=True, exist_ok=True)
        self.signature = ""
        self.photo = None

        frame = tk.Frame(parent, bg=PANEL)
        tk.Label(frame, text=f"LIVE BUILD · PANE {pane}", fg=DIM, bg=PANEL,
                 font=("Consolas", 10, "bold")).pack(anchor="w", padx=8, pady=4)
        self.label = tk.Label(frame, bg=BG, fg=DIM, font=("Consolas", 10),
                              text="BUILDING…")
        self.label.pack(fill="both", expand=True, padx=6, pady=6)
        self.frame = frame

    def _placeholder(self, text: str) -> None:
        image = Image.new("RGB", (640, 380), (14, 16, 19))
        draw = ImageDraw.Draw(image)
        draw.text((20, 20), text, fill=(188, 196, 207))
        self.photo = ImageTk.PhotoImage(image)
        self.label.configure(image=self.photo, text="")

    def update(self) -> None:
        index = self.app / "index.html"
        if not index.is_file():
            if self.signature != "none":
                self.signature = "none"
                self._placeholder("WAITING FOR BUILD…")
            return
        files = [index, self.app / "styles.css", self.app / "app.js",
                 self.app / "usage.js"]
        signature = "|".join(
            f"{p.name}:{int(p.stat().st_mtime * 1000)}"
            for p in files if p.is_file()
        )
        if signature == self.signature:
            return
        self.signature = signature
        try:
            self.shot.parent.mkdir(parents=True, exist_ok=True)
            if CHROME.is_file():
                subprocess.run(
                    [str(CHROME), "--headless=new", "--disable-gpu",
                     "--no-sandbox", "--hide-scrollbars",
                     "--window-size=800,460",
                     f"--screenshot={self.shot}", index.as_uri()],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=12,
                )
            if not self.shot.is_file():
                self._placeholder("SCREENSHOT UNAVAILABLE")
                return
            image = Image.open(self.shot).convert("RGB")
            image.thumbnail((780, 450))
            self.photo = ImageTk.PhotoImage(image)
            self.label.configure(image=self.photo, text="")
        except Exception:
            self._placeholder("PREVIEW ERROR")


class DemoWindow:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("SI Console — Orchestrator Demo")
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = min(1500, max(1100, screen_w - 24))
        height = min(900, max(720, screen_h - 100))
        self.root.geometry(f"{width}x{height}+8+8")
        self.root.configure(bg=BG)
        self.default_prompt = demo_engine.DEFAULT_PROMPT

        # Prompt bar is packed before the expanding body so it can never
        # be pushed off the bottom of the screen.
        bottom = tk.Frame(root, bg=PANEL, height=64)
        bottom.pack(fill="x", side="bottom")
        tk.Label(bottom, text="Insert prompt:", fg=DIM, bg=PANEL,
                 font=("Consolas", 10, "bold")).pack(side="left", padx=(10, 4))
        self.prompt = tk.Entry(bottom, bg=BG, fg=INK, insertbackground=GREEN,
                               font=("Consolas", 12))
        self.prompt.pack(fill="x", expand=True, side="left", padx=4, pady=12)
        self.prompt.insert(0, self.default_prompt)
        self.prompt.bind("<Return>", lambda _: self.new_demo())
        self.prompt.focus_set()
        tk.Button(bottom, text="New Demo ▶", bg="#2f7d5b", fg="white",
                  font=("Consolas", 12, "bold"), command=self.new_demo).pack(
                      side="right", padx=10, pady=12)

        top = tk.Frame(root, bg=PANEL, height=36)
        top.pack(fill="x", side="top")
        self.status = tk.Label(top, text="● idle", fg=DIM, bg=PANEL,
                               font=("Consolas", 11, "bold"))
        self.status.pack(side="left", padx=12)
        self.cost = tk.Label(top, text="0 calls · $0.0000", fg=GREEN, bg=PANEL,
                             font=("Consolas", 11))
        self.cost.pack(side="right", padx=12)

        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True)
        self.columns = {}
        self.previews = {}
        for col, pane in enumerate(d.PANES):
            column = Column(body, pane)
            column.frame.grid(row=0, column=col, sticky="nsew", padx=4, pady=6)
            body.columnconfigure(col, weight=1, uniform="pane")
            self.columns[pane] = column

            preview = PreviewPanel(body, pane)
            preview.frame.grid(row=1, column=col, sticky="nsew", padx=4, pady=6)
            self.previews[pane] = preview
        body.rowconfigure(0, weight=0, minsize=300)
        body.rowconfigure(1, weight=1)
        self.root.after(1500, self._refresh_previews)
        self.root.after(250, self.poll)

    def new_demo(self) -> None:
        prompt = self.prompt.get().strip() or self.default_prompt
        started, status = demo_engine.start(prompt)
        if not started:
            for column in self.columns.values():
                column.text.insert(
                    "end", f"--:--:--  warn    {status}\n", "warn"
                )
            return
        for column in self.columns.values():
            column.reset_logs()
        for preview in self.previews.values():
            preview.signature = ""

    def _refresh_previews(self) -> None:
        for pane in d.PANES:
            self.previews[pane].update()
        self.root.after(1500, self._refresh_previews)

    def poll(self) -> None:
        snap = demo_engine.snapshot()
        for pane, column in self.columns.items():
            column.render(snap)
            for entry in snap["logs"]:
                if entry.get("pane") == pane or entry.get("pane") == "SYS":
                    column.add(entry)
        state = snap["status"] or ("building" if snap["running"] else "idle")
        self.status.configure(
            text=f"● {state} · started {snap['started'] or '--:--:--'}"
        )
        calls = sum(int(v.get("calls") or 0) for v in snap["results"].values())
        cost = sum(float(v.get("cost_usd") or 0) for v in snap["results"].values())
        self.cost.configure(text=f"{calls} calls · ${cost:.4f}")
        self.root.after(250, self.poll)


def main() -> None:
    root = tk.Tk()
    app = DemoWindow(root)
    if "--autostart" in sys.argv:
        root.after(500, app.new_demo)
    root.mainloop()


if __name__ == "__main__":
    main()
