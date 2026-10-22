/* Apply the saved theme before styles paint; no account or server state needed. */
(function () {
  'use strict';

  const storageKey = 'job-tracker-theme';
  const root = document.documentElement;
  const validTheme = value => value === 'light' || value === 'dark';
  let preference = null;
  let media = null;

  try {
    const saved = window.localStorage.getItem(storageKey);
    if (validTheme(saved)) preference = saved;
  } catch (_) {
    // Private browsing or browser policies can make storage unavailable.
  }
  try {
    if (window.matchMedia) media = window.matchMedia('(prefers-color-scheme: dark)');
  } catch (_) {
    // Light mode remains usable if media queries are unavailable.
  }

  function resolvedTheme() {
    return preference || (media && media.matches ? 'dark' : 'light');
  }

  function updateButtons() {
    const dark = root.dataset.theme === 'dark';
    document.querySelectorAll('[data-theme-toggle]').forEach(button => {
      button.setAttribute('aria-checked', String(dark));
      button.title = `Switch to ${dark ? 'light' : 'dark'} mode`;
      const label = button.querySelector('[data-theme-label]');
      if (label) label.textContent = dark ? 'Dark mode' : 'Light mode';
    });
  }

  function applyTheme() {
    const theme = resolvedTheme();
    root.classList.toggle('dark', theme === 'dark');
    root.dataset.theme = theme;
    root.style.colorScheme = theme;
    updateButtons();
    window.dispatchEvent(new CustomEvent('themechange', { detail: { theme } }));
  }

  function bindButtons() {
    updateButtons();
    document.querySelectorAll('[data-theme-toggle]').forEach(button => {
      button.addEventListener('click', function () {
        preference = root.dataset.theme === 'dark' ? 'light' : 'dark';
        applyTheme();
        try {
          window.localStorage.setItem(storageKey, preference);
        } catch (_) {
          // Keep the user's choice for this page even if saving is blocked.
        }
      });
    });
  }

  applyTheme();
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindButtons, { once: true });
  } else {
    bindButtons();
  }

  if (media) {
    const followSystem = () => { if (!preference) applyTheme(); };
    if (media.addEventListener) media.addEventListener('change', followSystem);
    else if (media.addListener) media.addListener(followSystem);
  }

  window.addEventListener('storage', function (event) {
    if (event.key !== storageKey && event.key !== null) return;
    try {
      if (event.storageArea && event.storageArea !== window.localStorage) return;
    } catch (_) {
      return;
    }
    preference = validTheme(event.newValue) ? event.newValue : null;
    applyTheme();
  });

  // Back/Forward may restore an old page without rerunning its head script.
  window.addEventListener('pageshow', function (event) {
    if (!event.persisted) return;
    try {
      const saved = window.localStorage.getItem(storageKey);
      preference = validTheme(saved) ? saved : null;
    } catch (_) {
      // Retain the working in-memory preference when storage is unavailable.
    }
    applyTheme();
  });
}());
