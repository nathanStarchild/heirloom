/* Shared page behaviour: message pop-ups and a CSRF-aware fetch helper. */
(function () {
  "use strict";

  const LEVELS = {
    debug: "secondary",
    info: "info",
    success: "success",
    warning: "warning",
    error: "danger",
    danger: "danger",
  };
  const DARK_LEVELS = new Set(["secondary", "success", "danger"]);
  const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS", "TRACE"]);

  /**
   * Show a toast message. `level` is a Django message level tag
   * (debug, info, success, warning, error). Warnings and errors stay
   * until dismissed.
   */
  function showMessage(text, level = "info") {
    const bsLevel = LEVELS[level] || "info";
    const toastEl = document
      .getElementById("message-template")
      .content.firstElementChild.cloneNode(true);
    const urgent = bsLevel === "danger" || bsLevel === "warning";
    const $toast = $(toastEl)
      .addClass(`text-bg-${bsLevel}`)
      .attr({
        role: urgent ? "alert" : "status",
        "aria-live": urgent ? "assertive" : "polite",
      });
    $toast.find(".toast-body").text(String(text));
    if (DARK_LEVELS.has(bsLevel)) {
      $toast.find(".btn-close").attr("data-bs-theme", "dark");
    }
    $("#message-container").append(toastEl);
    // Bootstrap's dotted event names clash with Cash namespaces, so use the DOM API.
    toastEl.addEventListener("hidden.bs.toast", () => toastEl.remove());
    bootstrap.Toast.getOrCreateInstance(toastEl, { autohide: !urgent }).show();
    return toastEl;
  }

  function getCookie(name) {
    const prefix = `${name}=`;
    for (const part of document.cookie.split(";")) {
      const cookie = part.trim();
      if (cookie.startsWith(prefix)) {
        return decodeURIComponent(cookie.slice(prefix.length));
      }
    }
    return null;
  }

  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return (meta && meta.content) || getCookie("csrftoken") || "";
  }

  function toParams(data) {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(data)) {
      for (const item of Array.isArray(value) ? value : [value]) {
        if (item !== null && item !== undefined) {
          params.append(key, item);
        }
      }
    }
    return params;
  }

  /**
   * Fetch from the app and parse a JSON response.
   *
   * `options` accepts the usual fetch options plus `data`: a FormData or a
   * plain object (arrays become repeated keys). Data is sent form-encoded
   * so Django forms can validate `request.POST`, or as query parameters
   * for GET. The method defaults to POST when data is given. Unsafe
   * methods send Django's CSRF token.
   *
   * Resolves to `{ ok, status, data }`, where `data` is the parsed JSON
   * body or null. Network failures and non-JSON error responses are
   * reported with showMessage(); network failures also reject.
   */
  async function fetchJSON(url, options = {}) {
    const { data, ...init } = options;
    const method = (init.method || (data === undefined ? "GET" : "POST")).toUpperCase();
    const headers = new Headers(init.headers);
    headers.set("Accept", "application/json");
    headers.set("X-Requested-With", "XMLHttpRequest");
    if (!SAFE_METHODS.has(method)) {
      headers.set("X-CSRFToken", getCsrfToken());
    }

    let target = url;
    let body = init.body;
    if (data !== undefined) {
      if (method === "GET" || method === "HEAD") {
        const fullUrl = new URL(url, window.location.href);
        for (const [key, value] of toParams(data)) {
          fullUrl.searchParams.append(key, value);
        }
        target = fullUrl.toString();
      } else {
        body = data instanceof FormData ? data : toParams(data);
      }
    }

    let response;
    try {
      response = await fetch(target, {
        ...init,
        method,
        headers,
        body,
        credentials: "same-origin",
      });
    } catch (error) {
      showMessage("Could not reach the server. Check the connection and try again.", "error");
      throw error;
    }

    const isJSON = (response.headers.get("Content-Type") || "").includes("application/json");
    const responseData = isJSON ? await response.json() : null;
    if (!response.ok && !isJSON) {
      showMessage(`The request failed (${response.status} ${response.statusText}).`, "error");
    }
    return { ok: response.ok, status: response.status, data: responseData };
  }

  window.showMessage = showMessage;
  window.fetchJSON = fetchJSON;
  window.getCsrfToken = getCsrfToken;

  $(function () {
    const el = document.getElementById("django-messages");
    if (el) {
      for (const message of JSON.parse(el.textContent)) {
        showMessage(message.message, message.level);
      }
    }
  });
})();
