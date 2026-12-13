(() => {
  const dialog = document.getElementById("premium-offer");
  if (!dialog) return;

  const key = `premium-offer-dismissed-${dialog.dataset.userId}`;
  const week = 7 * 24 * 60 * 60 * 1000;
  let previouslyFocused = null;
  let lastDismissed = 0;
  try {
    lastDismissed = Number(localStorage.getItem(key)) || 0;
  } catch (_) {
    // Continue without persistence if browser storage is unavailable.
  }
  if (Date.now() - lastDismissed < week) return;

  const close = () => {
    dialog.hidden = true;
    previouslyFocused?.focus();
    try {
      localStorage.setItem(key, String(Date.now()));
    } catch (_) {
      // The dialog still closes if browser storage is unavailable.
    }
  };
  dialog.querySelectorAll("[data-premium-close]").forEach((button) => {
    button.addEventListener("click", close);
  });
  document.addEventListener("keydown", (event) => {
    if (dialog.hidden) return;
    if (event.key === "Escape") {
      close();
      return;
    }
    if (event.key === "Tab") {
      const focusable = [...dialog.querySelectorAll("a[href], button:not([disabled])")];
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  });
  window.setTimeout(() => {
    previouslyFocused = document.activeElement;
    dialog.hidden = false;
    dialog.querySelector(".premium-offer-close")?.focus();
  }, 4500);
})();
