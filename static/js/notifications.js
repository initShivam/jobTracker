/*
 * Centralized temporary-notification behavior.
 *
 * Django messages opt into auto-dismiss by rendering the
 * data-auto-dismiss-notification attribute. Notifications marked persistent
 * remain visible until the user closes them. A WeakMap gives every element
 * its own timer and lets removed nodes be released without shared timer state.
 */
(function () {
  'use strict';

  const AUTO_DISMISS_MS = 3000;
  const notificationSelector = '[data-auto-dismiss-notification]';
  const timers = new WeakMap();

  function clearTimer(notification) {
    const timer = timers.get(notification);
    if (timer === undefined) return;

    window.clearTimeout(timer);
    timers.delete(notification);
  }

  function dismiss(notification) {
    if (!notification) return;

    clearTimer(notification);
    notification.remove();
  }

  function schedule(notification) {
    if (!(notification instanceof HTMLElement)) return;
    if (!notification.matches(notificationSelector)) return;
    if (notification.dataset.notificationPersistent === 'true') return;
    if (timers.has(notification)) return;

    const timer = window.setTimeout(function () {
      dismiss(notification);
    }, AUTO_DISMISS_MS);

    timers.set(notification, timer);
  }

  function initialize(root) {
    if (!root || root.nodeType !== Node.ELEMENT_NODE && root.nodeType !== Node.DOCUMENT_NODE) {
      return;
    }

    if (root.nodeType === Node.ELEMENT_NODE && root.matches(notificationSelector)) {
      schedule(root);
    }

    root.querySelectorAll(notificationSelector).forEach(schedule);
  }

  function cleanup(root) {
    if (!root || root.nodeType !== Node.ELEMENT_NODE) return;

    if (root.matches(notificationSelector)) {
      clearTimer(root);
    }

    root.querySelectorAll(notificationSelector).forEach(clearTimer);
  }

  function handleDismissClick(event) {
    if (!(event.target instanceof Element)) return;

    const dismissButton = event.target.closest('[data-notification-dismiss]');
    if (!dismissButton) return;

    const notification = dismissButton.closest('[data-notification]');
    dismiss(notification);
  }

  function start() {
    initialize(document);

    document.addEventListener('click', handleDismissClick);

    const observer = new MutationObserver(function (mutations) {
      mutations.forEach(function (mutation) {
        mutation.addedNodes.forEach(function (node) {
          if (node.nodeType === Node.ELEMENT_NODE) initialize(node);
        });
        mutation.removedNodes.forEach(function (node) {
          if (node.nodeType === Node.ELEMENT_NODE) cleanup(node);
        });
      });
    });

    observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start, { once: true });
  } else {
    start();
  }
}());
