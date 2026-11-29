// Voice ID page: while a set-up is waiting for, or on, the call, follow its progress and reload when it ends.
(() => {
  const card = document.querySelector("[data-voice-poll]");
  if (!card) return;
  const meter = card.querySelector("[data-voice-meter]");
  const done = card.querySelector("[data-voice-done]");
  let state = null;
  const tick = async () => {
    try {
      const resp = await fetch("/voice/state", { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
      if (!resp.ok) return;
      const data = await resp.json();
      const e = data.enrolment;
      if (!e || !["waiting", "in_call"].includes(e.state) || (state && e.state !== state)) {
        window.location.replace("/voice");
        return;
      }
      state = e.state;
      if (meter) meter.value = e.done;
      if (done) done.textContent = String(e.done);
    } catch (_) {
      /* the next tick tries again */
    }
  };
  setInterval(tick, 2000);
})();
