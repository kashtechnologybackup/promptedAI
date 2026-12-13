(() => {
  const fields = document.querySelectorAll(".planner-textarea");

  const updateHeightAndCount = (field) => {
    field.style.height = "auto";
    field.style.height = `${Math.min(field.scrollHeight, window.innerHeight * 0.62)}px`;
    const counter = document.getElementById(field.getAttribute("aria-describedby"));
    if (counter) {
      const limit = Number(field.maxLength);
      counter.textContent = `${field.value.length.toLocaleString()} / ${limit.toLocaleString()}`;
      counter.classList.toggle("near-limit", field.value.length >= limit * 0.9);
    }
  };

  fields.forEach((field) => {
    updateHeightAndCount(field);
    field.addEventListener("input", () => updateHeightAndCount(field));
    field.addEventListener("keydown", (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
        event.preventDefault();
        field.form?.requestSubmit();
      }
    });
  });

  document.querySelectorAll("[data-insert-template]").forEach((button) => {
    button.addEventListener("click", () => {
      const field = document.getElementById(button.dataset.editorTarget);
      if (!field) return;
      const template = button.dataset.insertTemplate.replaceAll("\\n", "\n");
      const start = field.selectionStart;
      const end = field.selectionEnd;
      const separator = start > 0 && field.value[start - 1] !== "\n" ? "\n" : "";
      const insert = separator + template;
      field.setRangeText(insert, start, end, "end");
      const placeholderStart = insert.indexOf("[");
      const placeholderEnd = insert.indexOf("]", placeholderStart + 1);
      if (placeholderStart >= 0 && placeholderEnd > placeholderStart) {
        const selectionStart = start + separator.length + placeholderStart + 1;
        field.setSelectionRange(selectionStart, start + separator.length + placeholderEnd);
      }
      field.focus();
      updateHeightAndCount(field);
    });
  });

  document.querySelectorAll("[data-editor-expand]").forEach((button) => {
    button.addEventListener("click", () => {
      const field = document.getElementById(button.dataset.editorExpand);
      const editor = field?.closest(".planner-editor");
      if (!editor) return;
      const expanded = editor.classList.toggle("is-expanded");
      button.setAttribute("aria-pressed", String(expanded));
      button.textContent = expanded ? "Exit focus mode" : "Focus editor";
      if (expanded) field.focus();
      updateHeightAndCount(field);
    });
  });
})();
