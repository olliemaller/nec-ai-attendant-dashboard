// Health page: while an update installs, follow its progress, then reload to show the new version.
(() => {
  const box = document.querySelector("[data-install-state]");
  if (!box || !["queued", "running"].includes(box.dataset.installState)) return;
  const message = box.querySelector("[data-install-message]");
  let misses = 0;
  const tick = async () => {
    try {
      const resp = await fetch("/updates/install-status", { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
      if (!resp.ok) throw new Error(String(resp.status));
      const data = await resp.json();
      misses = 0;
      if (message && data.message) message.textContent = data.message;
      if (data.state === "done" || data.state === "failed") window.location.replace("/health#install");
    } catch (_) {
      // The dashboard restarts itself when it is the thing being updated: keep trying for a while.
      misses += 1;
      if (message && misses === 2) message.textContent = "Restarting…";
      if (misses > 90) window.location.replace("/health#install");
    }
  };
  setInterval(tick, 2000);
})();
