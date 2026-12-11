/* Shared Dark / White (Light) Mode + Per-Gamemode Visual Theme Controller */
(() => {
  "use strict";

  const STORAGE_KEY = "agm_theme";
  const VALID_GAME_THEMES = new Set(["tb", "bmr", "snv", "javis"]);
  const listeners = new Set();

  function detectInitial() {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved === "light" || saved === "dark") return saved;
    } catch {}
    try {
      if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
        return "light";
      }
    } catch {}
    return "dark";
  }

  let current = detectInitial();
  let currentGameTheme = "tb";
  document.documentElement.dataset.theme = current;
  document.documentElement.dataset.gameTheme = currentGameTheme;

  function notify() {
    listeners.forEach((fn) => {
      try { fn(current, currentGameTheme); } catch {}
    });
  }

  function apply(theme, persist = true) {
    current = theme === "light" ? "light" : "dark";
    document.documentElement.dataset.theme = current;
    if (persist) {
      try { localStorage.setItem(STORAGE_KEY, current); } catch {}
    }
    updateButtons();
    notify();
  }

  function setGameTheme(gameTheme) {
    const next = VALID_GAME_THEMES.has(gameTheme) ? gameTheme : "tb";
    if (next === currentGameTheme) return;
    currentGameTheme = next;
    document.documentElement.dataset.gameTheme = currentGameTheme;
    notify();
  }

  function updateButtons() {
    document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
      const isLight = current === "light";
      btn.textContent = isLight ? "🌙 Dark" : "☀️ Light";
      btn.setAttribute("aria-label", isLight ? "Switch to Dark Mode" : "Switch to Light Mode");
      btn.title = isLight ? "Switch to Dark Mode" : "Switch to Light Mode";
    });
  }

  function bindAll() {
    document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
      if (btn.dataset.themeBound) return;
      btn.dataset.themeBound = "1";
      btn.addEventListener("click", () => apply(current === "light" ? "dark" : "light"));
    });
    updateButtons();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bindAll);
  } else {
    bindAll();
  }

  // Keep multiple open tabs (e.g. /host + /tv) in sync automatically!
  window.addEventListener("storage", (e) => {
    if (e.key === STORAGE_KEY && (e.newValue === "light" || e.newValue === "dark")) {
      apply(e.newValue, false);
    }
  });

  window.AGMTheme = {
    get: () => current,
    getGameTheme: () => currentGameTheme,
    set: (t) => apply(t, true),
    setGameTheme,
    toggle: () => apply(current === "light" ? "dark" : "light", true),
    onChange: (fn) => { listeners.add(fn); return () => listeners.delete(fn); },
  };
})();
