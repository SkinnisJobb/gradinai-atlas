/* The product website's one script. First-party, no dependency, no build step, run under
   `script-src 'self'; connect-src 'none'` (the policy is a meta tag in index.html).

   It does one thing: in "The work is drawn on the system it changes", the towns become buttons,
   and picking one narrows the list beside the map to the work on that part. With this file
   blocked the whole list is shown, so nothing on the page depends on it.

   Rules it keeps, checked by backend/verify_landing_v2.py: no eval, no string timers, no HTML
   built from strings, no request of any kind, nothing read from the URL, cookies or storage. */
(function () {
  "use strict";
  var map = document.getElementById("map"), title = document.getElementById("scope");
  if (!map || !title) return;
  var all = title.textContent, chosen = null, towns = [];
  var items = document.querySelectorAll(".work [data-at]");

  var reset = document.createElement("button");
  reset.type = "button";
  reset.className = "reset off";
  reset.textContent = "Show the whole shop";
  reset.addEventListener("click", function () { choose(null); });
  document.querySelector(".cards").after(reset);

  function choose(town) {
    chosen = town;
    var part = town ? town.getAttribute("data-part") : null;
    title.textContent = town ? "Work on " + town.textContent : all;
    towns.forEach(function (t) { t.setAttribute("aria-pressed", String(t === town)); });
    items.forEach(function (li) {
      var on = !part || li.getAttribute("data-at").split(" ").indexOf(part) !== -1;
      li.classList.toggle("off", !on);
    });
    reset.classList.toggle("off", !town);
  }

  map.querySelectorAll("[data-part]").forEach(function (span) {
    var b = document.createElement("button");
    b.type = "button";
    b.className = span.className;
    b.setAttribute("data-part", span.getAttribute("data-part"));
    b.setAttribute("aria-pressed", "false");
    while (span.firstChild) b.appendChild(span.firstChild);
    span.replaceWith(b);
    b.addEventListener("click", function () { choose(chosen === b ? null : b); });
    towns.push(b);
  });
}());
