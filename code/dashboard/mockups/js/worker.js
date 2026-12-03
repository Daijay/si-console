/* Worker screen. Read-only view of the newest worker notes and the
   decision model's latest score. No buttons: approval stays physical. */
(function () {
  const root = document.getElementById("worker");
  if (!root) return;
  const esc = (v) => String(v == null ? "" : v).replace(
    /[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]
  );
  async function paint() {
    try {
      const response = await fetch("/api/ui/worker", { cache: "no-store" });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      const judge = data.judge
        ? `Confidence ${Number(data.judge.score).toFixed(2)} · ${data.judge.tier}`
        : "No judge call yet";
      const notes = (data.notes || []).map(
        (n) => `<div class="note"><span class="id">${esc(n.id)}</span> ` +
               `<span class="muted">${esc(n.status)}</span><br>${esc(n.summary)}</div>`
      ).join("") || '<p class="muted">No worker notes yet.</p>';
      root.innerHTML = `<p class="muted">${judge}</p>${notes}`;
    } catch (err) {
      root.textContent = "Worker view offline.";
    }
  }
  paint();
  setInterval(paint, 2000);
})();
