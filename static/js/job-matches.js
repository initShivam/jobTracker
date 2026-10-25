(function () {
  "use strict";

  function setRefreshState(form) {
    if (form.dataset.refreshing === "true") {
      return false;
    }

    form.dataset.refreshing = "true";
    form.setAttribute("aria-busy", "true");
    var button = form.querySelector("[data-refresh-button]");
    if (button) {
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      var label = button.querySelector(".jm-refresh-label");
      var progress = button.querySelector("[data-refresh-progress]");
      if (label) {
        label.hidden = true;
      }
      if (progress) {
        progress.hidden = false;
      }
    }

    var status = document.querySelector("[data-refresh-status]");
    if (status) {
      status.hidden = false;
    }
    return true;
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-refresh-form]").forEach(function (form) {
      form.addEventListener("submit", function (event) {
        if (!setRefreshState(form)) {
          event.preventDefault();
        }
      });
    });
  });
})();
