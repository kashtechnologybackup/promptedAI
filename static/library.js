(() => {
  const search = document.querySelector(".library-search");
  if (!search) return;
  const input = search.querySelector("input");
  const projects = [...document.querySelectorAll(".project-steps")].map(section => ({
    section,
    name: section.querySelector(".library-heading").innerText.toLowerCase(),
    cards: [...section.querySelectorAll(".project-step-card")].map(card => ({
      card,
      text: [".saved-prompt-meta", ".project-copy-text"]
        .map(selector => card.querySelector(selector).textContent).join(" ").toLowerCase()
    }))
  }));
  function filter() {
    const query = input.value.trim().toLowerCase();
    let matches = 0;
    for (const {section, name, cards} of projects) {
      const whole = name.includes(query);
      let found = whole;
      for (const {card, text} of cards) {
        card.hidden = !whole && !text.includes(query);
        if (!card.hidden) found = true;
      }
      section.hidden = !found && !section.querySelector("#prompt-editor");
      if (found) matches++;
    }
    document.getElementById("no-matches").hidden = matches > 0;
  }
  search.hidden = false;
  input.addEventListener("input", filter);
  window.addEventListener("pageshow", filter);
  document.querySelectorAll(".cancel-removal").forEach(button => {
    button.hidden = false;
    button.addEventListener("click", () => {
      const details = button.closest("details");
      details.open = false;
      details.querySelector("summary").focus();
    });
  });
  document.addEventListener("click", event => {
    document.querySelectorAll(".item-options[open]").forEach(menu => {
      if (!menu.contains(event.target)) menu.open = false;
    });
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      const menu = document.querySelector(".item-options[open]");
      if (menu) {
        menu.open = false;
        menu.querySelector("summary").focus();
      }
    }
  });
})();
