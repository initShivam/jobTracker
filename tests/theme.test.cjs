'use strict';

// Run from the repository root: node --test tests/theme.test.cjs
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const THEME_KEY = 'job-tracker-theme';
const MEDIA_QUERY = '(prefers-color-scheme: dark)';
const scriptPath = path.join(__dirname, '..', 'static', 'js', 'theme.js');
const scriptSource = readFileSync(scriptPath, 'utf8');

// These mocks model only browser boundaries. All theme decisions and handlers
// come from the production script, evaluated in a fresh realm for each page.
class EventTargetMock {
  constructor() {
    this.listeners = new Map();
  }

  addEventListener(type, callback, options = {}) {
    const listeners = this.listeners.get(type) || [];
    if (!listeners.some((listener) => listener.callback === callback)) {
      listeners.push({ callback, once: Boolean(options && options.once) });
    }
    this.listeners.set(type, listeners);
  }

  removeEventListener(type, callback) {
    this.listeners.set(type, (this.listeners.get(type) || [])
      .filter((listener) => listener.callback !== callback));
  }

  dispatchEvent(event) {
    event.target = this;
    event.currentTarget = this;
    for (const listener of [...(this.listeners.get(event.type) || [])]) {
      if (listener.once) this.removeEventListener(event.type, listener.callback);
      if (typeof listener.callback === 'function') {
        listener.callback.call(this, event);
      } else {
        listener.callback.handleEvent(event);
      }
    }
    if (typeof this[`on${event.type}`] === 'function') {
      this[`on${event.type}`](event);
    }
    return !event.defaultPrevented;
  }
}

class CustomEventMock {
  constructor(type, options = {}) {
    this.type = type;
    this.detail = options.detail;
    this.defaultPrevented = false;
  }

  preventDefault() {
    this.defaultPrevented = true;
  }
}

class ElementMock extends EventTargetMock {
  constructor(tagName, attributes = {}, children = []) {
    super();
    this.tagName = tagName.toUpperCase();
    this.attributes = new Map();
    this.children = children;
    this.dataset = {};
    this.style = {
      setProperty(name, value) {
        const property = name.replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
        this[property] = String(value);
      },
    };
    this.textContent = '';
    this.classes = new Set();
    this.classList = {
      contains: (name) => this.classes.has(name),
      add: (...names) => names.forEach((name) => this.classes.add(name)),
      remove: (...names) => names.forEach((name) => this.classes.delete(name)),
      toggle: (name, force) => {
        const enabled = force === undefined ? !this.classes.has(name) : Boolean(force);
        if (enabled) this.classes.add(name);
        else this.classes.delete(name);
        return enabled;
      },
    };
    for (const [name, value] of Object.entries(attributes)) this.setAttribute(name, value);
    for (const [property, attribute] of Object.entries({
      title: 'title', role: 'role', type: 'type',
      ariaChecked: 'aria-checked', ariaLabel: 'aria-label',
    })) {
      Object.defineProperty(this, property, {
        get: () => this.getAttribute(attribute) || '',
        set: (value) => this.setAttribute(attribute, value),
      });
    }
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
    if (name.startsWith('data-')) {
      const key = name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
      this.dataset[key] = String(value);
    }
    if (name === 'class') this.classes = new Set(String(value).split(/\s+/).filter(Boolean));
  }

  getAttribute(name) {
    if (name.startsWith('data-')) {
      const key = name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
      return Object.hasOwn(this.dataset, key) ? this.dataset[key] : null;
    }
    if (name === 'class') return [...this.classes].join(' ');
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }

  hasAttribute(name) {
    return this.getAttribute(name) !== null;
  }

  matches(selector) {
    const match = selector.match(/^(\w+)?\[([\w-]+)\]$/);
    assert.ok(match, `Unsupported mock selector: ${selector}`);
    return (!match[1] || match[1].toUpperCase() === this.tagName)
      && this.hasAttribute(match[2]);
  }

  querySelectorAll(selector) {
    return this.children.flatMap((child) => [
      ...(child.matches(selector) ? [child] : []),
      ...child.querySelectorAll(selector),
    ]);
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  click() {
    this.dispatchEvent(new CustomEventMock('click'));
  }
}

function createPage({
  saved = null,
  values = new Map(saved === null ? [] : [[THEME_KEY, saved]]),
  systemDark = false,
  hasMatchMedia = true,
  blockedStorageAccess = false,
  blockedRead = false,
  blockedWrite = false,
  readyState = 'loading',
  withToggle = true,
  withLabel = true,
  initiallyDark = false,
} = {}) {
  const writes = [];
  const storage = {
    getItem(key) {
      if (blockedRead) throw new Error('Storage read denied');
      return values.has(key) ? values.get(key) : null;
    },
    setItem(key, value) {
      writes.push([key, String(value)]);
      if (blockedWrite) throw new Error('Storage write denied');
      values.set(key, String(value));
    },
  };
  const root = new ElementMock('html', { class: 'h-full' });
  if (initiallyDark) root.classList.add('dark');
  const label = withLabel ? new ElementMock('span', { 'data-theme-label': '' }) : null;
  const button = withToggle ? new ElementMock('button', {
    'data-theme-toggle': '', type: 'button', role: 'switch', 'aria-label': 'Dark mode',
  }, label ? [label] : []) : null;
  const document = new EventTargetMock();
  Object.assign(document, {
    documentElement: root,
    readyState,
    body: readyState === 'loading' ? null : new ElementMock('body'),
    querySelectorAll(selector) {
      if (!this.body || !button) return [];
      return [...(button.matches(selector) ? [button] : []),
        ...button.querySelectorAll(selector)];
    },
    querySelector(selector) {
      return this.querySelectorAll(selector)[0] || null;
    },
  });
  const media = new EventTargetMock();
  Object.assign(media, {
    matches: systemDark,
    media: MEDIA_QUERY,
    addListener(callback) { this.addEventListener('change', callback); },
    removeListener(callback) { this.removeEventListener('change', callback); },
  });
  const sideEffects = [];
  const forbidden = (...args) => {
    sideEffects.push(args);
    assert.fail('Theme changes must not navigate or make network requests');
  };
  const location = { reload: forbidden, assign: forbidden, replace: forbidden };
  Object.defineProperty(location, 'href', {
    get: () => 'https://example.test/dashboard/', set: forbidden,
  });
  const window = new EventTargetMock();
  Object.assign(window, {
    document, CustomEvent: CustomEventMock,
    fetch: forbidden, XMLHttpRequest: forbidden, open: forbidden,
    navigator: { sendBeacon: forbidden }, console,
  });
  window.window = window;
  window.self = window;
  Object.defineProperty(window, 'location', { get: () => location, set: forbidden });
  Object.defineProperty(window, 'localStorage', {
    get() {
      if (blockedStorageAccess) throw new Error('Storage access denied');
      return storage;
    },
  });
  if (hasMatchMedia) {
    window.matchMedia = (query) => {
      assert.equal(query, MEDIA_QUERY);
      return media;
    };
  }
  const changes = [];
  window.addEventListener('themechange', (event) => changes.push({
    event, themeAtDispatch: root.dataset.theme,
  }));
  vm.runInNewContext(scriptSource, window, { filename: scriptPath, timeout: 1000 });

  return {
    root, button, label, document, window, media, storage, values, writes, changes, sideEffects,
    ready() {
      document.body = new ElementMock('body');
      document.readyState = 'interactive';
      document.dispatchEvent(new CustomEventMock('DOMContentLoaded'));
      window.dispatchEvent(new CustomEventMock('DOMContentLoaded'));
    },
    systemChange(dark) {
      media.matches = dark;
      media.dispatchEvent({ type: 'change', matches: dark, media: MEDIA_QUERY });
    },
    storageChange(key, newValue) {
      // Deliberately leave getItem's value stale: StorageEvent.newValue is the
      // authoritative change, even if another tab has already written again.
      window.dispatchEvent({ type: 'storage', key, newValue, storageArea: storage });
    },
  };
}

function assertTheme(page, theme, { controls = true } = {}) {
  assert.deepEqual(page.sideEffects, [], 'Theme selection is local, without network or navigation');
  assert.equal(page.root.dataset.theme, theme);
  assert.equal(page.root.classList.contains('dark'), theme === 'dark');
  assert.equal(page.root.style.colorScheme, theme);
  assert.equal(page.root.classList.contains('h-full'), true, 'Preserve unrelated HTML classes');
  if (controls && page.button) {
    assert.equal(page.button.getAttribute('role'), 'switch');
    assert.equal(page.button.getAttribute('aria-label'), 'Dark mode');
    assert.equal(page.button.getAttribute('aria-checked'), String(theme === 'dark'));
    assert.equal(page.button.title, `Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`);
    if (page.label) {
      assert.equal(page.label.textContent.trim(), theme === 'dark' ? 'Dark mode' : 'Light mode');
    }
  }
}

function assertThemeChange(page, previousCount, theme) {
  assert.ok(page.changes.length > previousCount, 'Notify window themechange subscribers');
  const { event, themeAtDispatch } = page.changes.at(-1);
  assert.ok(event instanceof CustomEventMock);
  assert.equal(event.detail.theme, theme);
  assert.equal(themeAtDispatch, theme, 'Update the root before notifying charts');
}

for (const theme of ['light', 'dark']) {
  test(`saved ${theme} overrides the opposite OS preference before DOM readiness`, () => {
    const page = createPage({ saved: theme, systemDark: theme === 'light' });
    assert.equal(page.document.body, null);
    assertTheme(page, theme, { controls: false });
    page.ready();
    assertTheme(page, theme);
  });
}

for (const systemDark of [false, true]) {
  test(`without a saved choice, OS ${systemDark ? 'dark' : 'light'} is applied synchronously`, () => {
    const page = createPage({ systemDark, initiallyDark: !systemDark });
    const theme = systemDark ? 'dark' : 'light';
    assertTheme(page, theme, { controls: false });
    page.ready();
    assertTheme(page, theme);
    assert.equal(page.values.has(THEME_KEY), false, 'OS defaults are not explicit saved choices');
  });
}

test('missing matchMedia falls back to light and still permits persistent toggling', () => {
  const page = createPage({ hasMatchMedia: false });
  assertTheme(page, 'light', { controls: false });
  page.ready();
  page.button.click();
  assertTheme(page, 'dark');
  assert.equal(page.values.get(THEME_KEY), 'dark');
  const nextPage = createPage({ values: page.values, hasMatchMedia: false, readyState: 'complete' });
  assertTheme(nextPage, 'dark');
});

test('invalid stored preferences fall back to the OS rather than becoming explicit choices', () => {
  for (const saved of ['', 'sepia', 'DARK', ' light ', 'null']) {
    for (const systemDark of [false, true]) {
      const page = createPage({ saved, systemDark, readyState: 'complete' });
      assertTheme(page, systemDark ? 'dark' : 'light');
      page.systemChange(!systemDark);
      assertTheme(page, systemDark ? 'light' : 'dark');
    }
  }
  const page = createPage({ saved: 'sepia', hasMatchMedia: false, readyState: 'complete' });
  assertTheme(page, 'light');
});

for (const readyState of ['interactive', 'complete']) {
  test(`binds immediately when document.readyState is ${readyState}`, () => {
    const page = createPage({ readyState, saved: 'dark' });
    assertTheme(page, 'dark');
    page.button.click();
    assertTheme(page, 'light');
    assert.equal(page.values.get(THEME_KEY), 'light');
  });
}

test('DOMContentLoaded binds the button discovered after the head script executes', () => {
  const page = createPage({ saved: 'light' });
  assert.equal(page.document.querySelector('[data-theme-toggle]'), null);
  assertTheme(page, 'light', { controls: false });
  page.ready();
  assertTheme(page, 'light');
  page.button.click();
  assertTheme(page, 'dark');
});

test('repeated clicks update accessible state, notify charts and persist across pages', () => {
  const page = createPage({ readyState: 'complete' });
  assertTheme(page, 'light');
  for (const theme of ['dark', 'light', 'dark', 'light']) {
    const previousCount = page.changes.length;
    page.button.click();
    assertTheme(page, theme);
    assertThemeChange(page, previousCount, theme);
    assert.equal(page.values.get(THEME_KEY), theme);
    assert.deepEqual(page.writes.at(-1), [THEME_KEY, theme]);

    const nextPage = createPage({
      values: page.values, systemDark: theme === 'light', readyState: 'complete',
    });
    assertTheme(nextPage, theme);
  }
});

test('the current-mode label is optional', () => {
  const page = createPage({ withLabel: false, readyState: 'complete' });
  assertTheme(page, 'light');
  page.button.click();
  assertTheme(page, 'dark');
});

test('a document without a toggle can still initialize and follow the OS', () => {
  const page = createPage({ withToggle: false });
  assertTheme(page, 'light');
  page.ready();
  page.systemChange(true);
  assertTheme(page, 'dark');
});

for (const failure of ['blockedRead', 'blockedStorageAccess']) {
  test(`${failure} falls back to the OS and retains a clicked choice in memory`, () => {
    const page = createPage({
      [failure]: true, systemDark: true, readyState: 'complete',
    });
    assertTheme(page, 'dark');
    page.button.click();
    assertTheme(page, 'light');
    page.systemChange(false);
    page.systemChange(true);
    assertTheme(page, 'light');
    page.button.click();
    assertTheme(page, 'dark');
  });
}

test('failed writes do not roll back the UI or let OS changes override the in-memory choice', () => {
  const page = createPage({ saved: 'light', blockedWrite: true, readyState: 'complete' });
  const previousCount = page.changes.length;
  page.button.click();
  assertTheme(page, 'dark');
  assertThemeChange(page, previousCount, 'dark');
  assert.deepEqual(page.writes.at(-1), [THEME_KEY, 'dark']);
  assert.equal(page.values.get(THEME_KEY), 'light', 'The failed write leaves old storage intact');
  page.systemChange(true);
  page.systemChange(false);
  assertTheme(page, 'dark');
  page.button.click();
  assertTheme(page, 'light');
  page.systemChange(true);
  assertTheme(page, 'light');
});

test('OS changes update the root, switch and chart event until the user clicks', () => {
  const page = createPage({ readyState: 'complete' });
  for (const systemDark of [true, false]) {
    const previousCount = page.changes.length;
    page.systemChange(systemDark);
    const theme = systemDark ? 'dark' : 'light';
    assertTheme(page, theme);
    assertThemeChange(page, previousCount, theme);
    assert.equal(page.values.has(THEME_KEY), false);
  }
  page.button.click();
  assertTheme(page, 'dark');
  page.systemChange(true);
  page.systemChange(false);
  assertTheme(page, 'dark');
});

test('OS changes respect either valid saved preference', () => {
  for (const theme of ['light', 'dark']) {
    const page = createPage({ saved: theme, readyState: 'complete' });
    for (const systemDark of [true, false, true]) {
      page.systemChange(systemDark);
      assertTheme(page, theme);
    }
  }
});

test('cross-tab theme events use newValue, update controls and notify charts without writing back', () => {
  const page = createPage({ saved: 'light', readyState: 'complete' });
  for (const theme of ['dark', 'light']) {
    const previousCount = page.changes.length;
    const previousWrites = page.writes.length;
    page.storageChange(THEME_KEY, theme);
    assertTheme(page, theme);
    assertThemeChange(page, previousCount, theme);
    assert.equal(page.writes.length, previousWrites, 'Storage sync must not create write loops');
    page.systemChange(theme === 'light');
    assertTheme(page, theme, { controls: true });
  }
  page.button.click();
  assertTheme(page, 'dark');
  assert.equal(page.values.get(THEME_KEY), 'dark');
});

test('unrelated storage events do not replace an explicit theme', () => {
  const page = createPage({ saved: 'dark', readyState: 'complete' });
  const previousCount = page.changes.length;
  page.storageChange('unrelated-preference', 'light');
  page.storageChange('unrelated-preference', null);
  assertTheme(page, 'dark');
  assert.equal(page.changes.length, previousCount);
});

test('invalid, removed and cleared cross-tab preferences resume OS fallback using event values', () => {
  const events = [
    [THEME_KEY, 'sepia'], [THEME_KEY, ''], [THEME_KEY, 'DARK'],
    [THEME_KEY, null], [null, null],
  ];
  for (const [key, newValue] of events) {
    for (const systemDark of [false, true]) {
      const page = createPage({
        saved: systemDark ? 'light' : 'dark', systemDark, readyState: 'complete',
      });
      const previousCount = page.changes.length;
      const previousWrites = page.writes.length;
      page.storageChange(key, newValue);
      const theme = systemDark ? 'dark' : 'light';
      assertTheme(page, theme);
      assertThemeChange(page, previousCount, theme);
      assert.equal(page.writes.length, previousWrites);
      page.systemChange(!systemDark);
      assertTheme(page, systemDark ? 'light' : 'dark');
    }
  }
});

test('clearing cross-tab storage falls back to light when matchMedia is unavailable', () => {
  const page = createPage({ saved: 'dark', hasMatchMedia: false, readyState: 'complete' });
  page.storageChange(null, null);
  assertTheme(page, 'light');
  page.button.click();
  assertTheme(page, 'dark');
});

test('Back/Forward cache restoration reads the latest saved preference', () => {
  const page = createPage({ saved: 'light', readyState: 'complete' });
  page.values.set(THEME_KEY, 'dark');
  page.window.dispatchEvent({ type: 'pageshow', persisted: true });
  assertTheme(page, 'dark');
  page.values.delete(THEME_KEY);
  page.window.dispatchEvent({ type: 'pageshow', persisted: true });
  assertTheme(page, 'light');
});

test('restoring a page with blocked storage preserves its in-memory choice', () => {
  const page = createPage({ blockedStorageAccess: true, readyState: 'complete' });
  page.button.click();
  page.window.dispatchEvent({ type: 'pageshow', persisted: true });
  assertTheme(page, 'dark');
});
