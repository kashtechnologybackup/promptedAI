(() => {
  const copyButtons = document.querySelectorAll(".saved-prompt-copy");

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const field = document.createElement("textarea");
    field.value = text;
    field.setAttribute("readonly", "");
    field.style.position = "fixed";
    field.style.opacity = "0";
    document.body.appendChild(field);
    field.select();
    const copied = document.execCommand("copy");
    field.remove();
    if (!copied) throw new Error("Clipboard copy failed");
  }

  copyButtons.forEach((button) => {
    button.addEventListener("click", async () => {
      const prompt = button.querySelector(".saved-prompt-text")?.textContent ?? "";
      const label = button.querySelector(".saved-prompt-copy-label");
      try {
        await copyText(prompt);
        if (label) label.textContent = "Copied to clipboard!";
      } catch (_) {
        if (label) label.textContent = "Copy failed — select the prompt text";
      }
      window.setTimeout(() => {
        if (label) label.textContent = "Click prompt to copy";
      }, 2200);
    });
  });
})();
