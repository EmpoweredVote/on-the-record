// One-pane meeting workspace: tab swapping (no reload), live status polling, and
// form interception (POST then re-fetch the active panel). Absorbs run.js (status
// stepper/log). Speaker review moved to the web admin panel on 2026-12-07.
(function () {
  const header = document.querySelector(".ws-header");
  if (!header) return;
  const id = header.getAttribute("data-meeting-id");
  const panel = document.getElementById("panel");
  let activeTab = header.getAttribute("data-active-tab");

  const enc = encodeURIComponent;

  // ---- Panel loading ------------------------------------------------------
  async function loadPanel(tab, push) {
    try {
      const resp = await fetch(`/meetings/${enc(id)}/panel/${enc(tab)}`);
      if (!resp.ok) return;
      panel.innerHTML = await resp.text();
    } catch (_) { return; }
    activeTab = tab;
    header.setAttribute("data-active-tab", tab);
    header.querySelectorAll(".tabstrip .tab").forEach((a) =>
      a.classList.toggle("active", a.getAttribute("data-tab") === tab));
    if (push) history.pushState({ tab }, "", `/meetings/${enc(id)}?tab=${enc(tab)}`);
    refreshStatus();
  }

  header.addEventListener("click", (e) => {
    const a = e.target.closest(".tabstrip .tab");
    if (!a) return;
    e.preventDefault();
    loadPanel(a.getAttribute("data-tab"), true);
  });

  window.addEventListener("popstate", (e) => {
    const tab = (e.state && e.state.tab) || new URLSearchParams(location.search).get("tab") || activeTab;
    loadPanel(tab, false);
  });

  // ---- Form interception --------------------------------------------------
  // In-panel forms POST via fetch, then the active panel is re-fetched. Forms
  // marked data-navigate (kebab Clean up / Delete) submit normally (full nav).
  document.addEventListener("submit", async (e) => {
    const form = e.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.hasAttribute("data-navigate")) return;          // let it navigate
    if (!panel.contains(form)) return;                        // only in-panel forms
    e.preventDefault();

    if (form.hasAttribute("data-rerun-names")) { rerunNames(form); return; }

    const isPublish = form.matches(".publish-form");
    const body = new FormData(form);

    let publishResult = "";
    try {
      const r = await fetch(form.action, { method: "POST", body, redirect: "manual" });
      if (isPublish) publishResult = await r.text();
    } catch (_) { /* best-effort; refresh shows current state */ }

    await loadPanel(activeTab, false);
    if (isPublish) {
      const slot = document.getElementById("publish-result");
      if (slot) slot.innerHTML = publishResult;
    }
  });

  // ---- Re-run name lookup -------------------------------------------------
  // POST starts a background job; poll /status while it runs, then reload the
  // Progress panel so its log shows the result. 409 = another run for this meeting is
  // still going: say so instead of silently doing nothing.
  async function rerunNames(form) {
    const msg = form.parentElement && form.parentElement.querySelector(".rerun-msg");
    const btn = form.querySelector("button");
    const say = (t) => { if (msg) { msg.hidden = false; msg.textContent = t; } };
    if (btn) btn.disabled = true;
    let r = null;
    try { r = await fetch(form.action, { method: "POST", redirect: "manual" }); } catch (_) { r = null; }
    if (!r || (r.type !== "opaqueredirect" && !r.ok)) {
      say(r && r.status === 409
        ? "A run is still in progress for this meeting. Try again when it ends."
        : "Could not start the name lookup.");
      if (btn) btn.disabled = false;
      return;
    }
    say("Name lookup running. This panel reloads when it ends.");
    const poll = async () => {
      let st = null;
      try {
        const resp = await fetch(`/meetings/${enc(id)}/status`);
        if (resp.ok) st = await resp.json();
      } catch (_) { st = null; }
      if (st && st.running) { setTimeout(poll, 2000); return; }
      if (activeTab === "progress") loadPanel("progress", false);
    };
    setTimeout(poll, 1500);
  }

  // ---- Live status --------------------------------------------------------
  async function refreshStatus() {
    let st;
    try {
      const resp = await fetch(`/meetings/${enc(id)}/status`);
      if (!resp.ok) return;
      st = await resp.json();
    } catch (_) { return; }

    // Header pills.
    const gate = document.getElementById("gate-pill");
    if (gate && st.review_status) {
      gate.textContent = st.review_status === "pass" ? "passed"
        : st.review_status === "review" ? "needs review"
        : st.review_status === "failed" ? "failed" : "—";
    }
    const live = document.getElementById("live-pill");
    if (live && st.is_live != null) {
      live.textContent = st.is_live ? "Live" : "Not live";
      live.className = "live-badge live-" + (st.is_live ? "live" : "notlive");
    }

    // Progress panel (if shown): update stepper + log in place, poll while running.
    const stepper = document.getElementById("stepper");
    if (stepper) {
      const logEl = document.getElementById("log");
      if (logEl && st.log_tail) { logEl.textContent = st.log_tail; logEl.scrollTop = logEl.scrollHeight; }
      stepper.querySelectorAll("li").forEach((li) => {
        const s = parseInt(li.getAttribute("data-stage"), 10);
        li.classList.toggle("done", s <= st.completed_stage);
        li.classList.toggle("current", s === st.completed_stage + 1 && st.running);
      });
      const err = document.getElementById("error-banner");
      if (err && st.exit_code != null && st.exit_code !== 0) {
        err.hidden = false;
        err.textContent = `Process exited with code ${st.exit_code}. See log below.`;
      }
      if (st.running) setTimeout(refreshStatus, 1500);
    }
  }

  // Initial paint: the shell server-rendered the active panel.
  refreshStatus();
})();
