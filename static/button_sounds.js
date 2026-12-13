(() => {
  const Audio = window.AudioContext || window.webkitAudioContext;
  const toggle = document.getElementById("button-sounds");
  if (!Audio || !toggle) return;
  const key = "promptedai.buttonSounds";
  let enabled = true;
  let context;
  function display() {
    toggle.textContent = enabled ? "Sounds on" : "Sounds off";
    toggle.setAttribute("aria-pressed", String(enabled));
  }
  function load() {
    try { enabled = localStorage.getItem(key) !== "off"; } catch { /* Private browsing */ }
    display();
  }
  function play() {
    if (!enabled) return;
    try {
      context ??= new Audio();
      if (context.state !== "running") context.resume().catch(() => {});
      const tone = context.createOscillator();
      const volume = context.createGain();
      const start = context.currentTime;
      tone.frequency.setValueAtTime(880, start);
      tone.frequency.exponentialRampToValueAtTime(410, start + 0.04);
      volume.gain.setValueAtTime(0, start);
      volume.gain.linearRampToValueAtTime(0.055, start + 0.002);
      volume.gain.exponentialRampToValueAtTime(0.0001, start + 0.045);
      tone.connect(volume);
      volume.connect(context.destination);
      tone.start(start);
      tone.stop(start + 0.05);
    } catch { /* Buttons still work when browser audio is unavailable. */ }
  }
  load();
  toggle.hidden = false;
  window.addEventListener("pageshow", load);
  window.addEventListener("storage", event => { if (event.key === key) load(); });
  toggle.addEventListener("click", () => {
    enabled = !enabled;
    try { localStorage.setItem(key, enabled ? "on" : "off"); } catch { /* Page only */ }
    display();
    play();
  });
  document.addEventListener("click", event => {
    const control = event.target.closest?.('button, summary, input[type="submit"], input[type="button"], [role="button"], a.button, a.library-add, a.edit-project-prompt, a.ai-launch');
    if (control && control !== toggle && !control.matches(':disabled, [aria-disabled="true"]')) play();
  }, true);
})();
