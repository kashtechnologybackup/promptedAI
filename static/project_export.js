const download = document.getElementById("download-result");
if (download) {
  download.hidden = false;
  download.addEventListener("click", () => {
    const file = new Blob([document.getElementById("result").textContent], {type: "text/plain;charset=utf-8"});
    const link = document.createElement("a");
    link.href = URL.createObjectURL(file);
    link.download = "project-result.txt";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  });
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
