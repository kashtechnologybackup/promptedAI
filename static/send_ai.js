(() => {
  const dialog = document.getElementById("send-ai");
  if (!dialog || !dialog.showModal) return;
  const tools = dialog.querySelector("select");
  const preview = dialog.querySelector("textarea");
  const status = dialog.querySelector('[role="status"]');
  const launch = dialog.querySelector(".ai-launch");
  const updateTool = () => {
    const option = tools.selectedOptions[0];
    launch.href = option.dataset.url;
    launch.textContent = "Open " + option.textContent + " ↗";
  };
  tools.addEventListener("change", updateTool);
  dialog.addEventListener("close", () => { preview.value = ""; });
  document.querySelectorAll(".send-ai-button").forEach(button => {
    button.hidden = false;
    button.addEventListener("click", async () => {
      const card = button.closest(".project-step-content, .feed-post, .variant");
      const text = card.querySelector(".handoff")?.value ?? card.querySelector(".editor")?.value ??
        card.querySelector(".project-copy-text, .feed-prompt-text")?.textContent;
      if (button.dataset.tool && [...tools.options].some(o => o.value === button.dataset.tool)) {
        tools.value = button.dataset.tool;
      }
      updateTool();
      preview.value = text || "";
      status.textContent = "Copying prompt…";
      launch.hidden = true;
      dialog.showModal();
      if (!text?.trim()) {
        status.textContent = "Enter a prompt first.";
        return;
      }
      try {
        await navigator.clipboard.writeText(text);
        status.textContent = "Prompt copied. Ready to paste.";
      } catch {
        if (!dialog.open) return;
        preview.focus();
        preview.select();
        status.textContent = "Copy the selected prompt manually before opening the tool.";
      }
      launch.hidden = false;
    });
  });
})();
