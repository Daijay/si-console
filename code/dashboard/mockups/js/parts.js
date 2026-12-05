/* Parts panel: one tile per part from GET /health/parts. Green is
pass, red is fail, grey/amber is skipped (never green). Tap a red
tile to see the reason and fix. This panel is off the demo screen:
it is linked from the debug view (worker.html). */
(function () {
  var params = new URLSearchParams(location.search);
  var lang = params.get("lang") === "zh" ? "zh" : "en";
  function t(key) {
    var table = (window.STRINGS && window.STRINGS[lang]) || {};
    return table[key] || (window.STRINGS && window.STRINGS.en[key]) || key;
  }
  function esc(text) {
    return String(text).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
    });
  }
  document.getElementById("parts-title").textContent = t("ui_parts_title");
  document.getElementById("parts-subtitle").textContent = t("ui_parts_subtitle");
  var box = document.getElementById("parts");
  var errorBox = document.getElementById("parts-error");
  fetch("/health/parts")
    .then(function (resp) {
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      return resp.json();
    })
    .then(function (data) {
      box.textContent = "";
      (data.parts || []).forEach(function (part) {
        var tile = document.createElement("button");
        tile.className = "tile " + part.status.toLowerCase();
        tile.setAttribute("data-part-id", part.id);
        tile.setAttribute("aria-label", part.id + ": " + part.status);
        tile.innerHTML =
          '<span class="id">' + esc(part.id) + '</span><br>' +
          '<span class="status">' + esc(part.status) + '</span>' +
          '<span class="detail"><b>' + esc(t("ui_parts_reason")) + '</b>' +
          esc(part.reason || "") +
          '<b>' + esc(t("ui_parts_fix")) + '</b>' +
          esc(part.fix || "") + '</span>';
        tile.addEventListener("click", function () {
          if (part.status === "FAIL") tile.classList.toggle("open");
        });
        box.appendChild(tile);
      });
    })
    .catch(function (err) {
      box.textContent = "";
      errorBox.textContent = "Could not load /health/parts: " + err.message;
    });
})();
