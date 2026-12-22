// Runs in the head, before the first paint, so the chosen theme never flashes.
(() => {
  const KEY = "transcriber.theme";
  const root = document.documentElement;
  const system = matchMedia("(prefers-color-scheme: dark)");
  const dark = () => (root.dataset.theme ? root.dataset.theme === "dark" : system.matches);

  const saved = localStorage.getItem(KEY);
  if (saved) root.dataset.theme = saved;

  document.addEventListener("DOMContentLoaded", () => {
    const button = document.getElementById("theme-toggle");
    const label = button.querySelector("span");
    const update = () => {
      label.textContent = button.title = dark() ? "Use light theme" : "Use dark theme";
      dispatchEvent(new Event("themechange"));
    };
    button.addEventListener("click", () => {
      const next = dark() ? "light" : "dark";
      // Choosing what the system already uses goes back to following it.
      if ((next === "dark") === system.matches) {
        delete root.dataset.theme;
        localStorage.removeItem(KEY);
      } else {
        root.dataset.theme = next;
        localStorage.setItem(KEY, next);
      }
      update();
    });
    system.addEventListener("change", update);
    update();
  });
})();
