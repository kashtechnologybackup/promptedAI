(() => {
  const form = document.querySelector("form[data-verification]");
  if (!form || !window.fetch || !window.AbortController) return;
  const button = form.querySelector("button");
  const status = form.querySelector('[role="status"]');
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (button.disabled) return;
    const label = button.textContent;
    button.disabled = true;
    button.textContent = "Sending…";
    status.hidden = false;
    status.className = "flash";
    status.textContent = "Requesting your verification link…";
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 25000);
    try {
      const response = await fetch(form.action, {
        method: "POST", body: new FormData(form), headers: {Accept: "application/json"},
        signal: controller.signal
      });
      if (response.redirected) {
        window.location.assign(response.url);
        return;
      }
      status.className = response.ok ? "flash success" : "flash error";
      if (response.status === 400) {
        status.textContent = "Your form expired. Reload this page and try again.";
        return;
      }
      const result = await response.json();
      status.textContent = result.message;
    } catch {
      status.className = "flash error";
      status.textContent = "We couldn’t confirm sending. Check your inbox before trying again.";
    } finally {
      clearTimeout(timer);
      button.disabled = false;
      button.textContent = label;
    }
  });
})();
