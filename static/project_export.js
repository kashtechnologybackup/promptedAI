const kind = document.getElementById("kind");
if (kind) {
  const updateQuestion = () => {
    document.getElementById("question").textContent = kind.selectedOptions[0].dataset.question;
  };
  kind.addEventListener("change", updateQuestion);
  window.addEventListener("pageshow", updateQuestion);
}
const generateForm = document.getElementById("generate-project");
if (generateForm) {
  const button = generateForm.querySelector("button");
  const label = button.textContent;
  generateForm.addEventListener("submit", () => {
    button.disabled = true;
    button.textContent = "Generating…";
  });
  window.addEventListener("pageshow", () => {
    button.disabled = false;
    button.textContent = label;
  });
}
