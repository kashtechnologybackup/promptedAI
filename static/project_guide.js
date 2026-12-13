const demo = document.querySelector(".packing-demo");
const items = [...demo.querySelectorAll("input")];
function showProgress() {
  const count = items.filter(item => item.checked).length;
  demo.querySelector("progress").value = count;
  demo.querySelector("#packed").textContent = count + " of " + items.length + " packed";
}
demo.addEventListener("change", showProgress);
showProgress();
