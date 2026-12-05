/* Laptop capture panel on the Item page: phone session, Take photo and review. */
(function () {
  "use strict";

  const POLL_DELAY_MS = 1000;
  const BADGES = {
    waiting: "text-bg-info",
    join_requested: "text-bg-warning",
    connected: "text-bg-success",
    denied: "text-bg-danger",
    disconnected: "text-bg-danger",
    ended: "text-bg-secondary",
  };
  const METHODS = {
    image_capture: "full camera resolution",
    image_capture_default: "camera default resolution",
    video_frame: "video frame (lower quality)",
  };

  const $panel = $("#capture-panel");
  if (!$panel.length) {
    return;
  }
  const stateUrl = $panel.attr("data-state-url");
  const startUrl = $panel.attr("data-start-url");
  const createUrl = $panel.attr("data-create-url");
  const testUrl = $panel.attr("data-test-url");
  const itemId = $panel.attr("data-item");
  const ZOOM_KEY = "heirloom-preview-zoom";
  const LOCK_BADGES = {
    locked: ["text-bg-success", "Locked"],
    auto: ["text-bg-secondary", "Automatic"],
    unsupported: ["text-bg-warning", "Cannot lock"],
    error: ["text-bg-danger", "Lock failed"],
  };

  let state = { session: null, capture: null };
  let pollTimer = null;
  let polling = false;
  let reviewCaptureId = null;
  let reviewFileUrl = null;

  function formatSize(bytes) {
    if (bytes >= 1048576) {
      return `${(bytes / 1048576).toFixed(1)} MB`;
    }
    return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  }

  function lastSeen(session) {
    if (!session.phone_last_seen) {
      return "";
    }
    const seconds = Math.max(0, Math.round((Date.now() - new Date(session.phone_last_seen)) / 1000));
    return `Last seen ${seconds} s ago`;
  }

  function exposureText(settings) {
    const parts = [];
    // exposureTime is in units of 100 microseconds.
    const seconds = settings.exposureTime / 10000;
    if (seconds > 0) {
      parts.push(seconds >= 1 ? `${seconds.toFixed(1)} s` : `1/${Math.round(1 / seconds)} s`);
    }
    if (settings.iso) {
      parts.push(`ISO ${Math.round(settings.iso)}`);
    }
    if (settings.colorTemperature) {
      parts.push(`${Math.round(settings.colorTemperature)} K`);
    }
    return parts.join(" · ");
  }

  function renderLock(session, connected) {
    $("#cp-camera").toggleClass("d-none", !connected);
    if (!connected) {
      return;
    }
    const report = session.camera_lock_status || {};
    const pending = (report.request || 0) !== session.camera_lock_request;
    let badge;
    let detail = "";
    if (pending) {
      badge = ["text-bg-info", session.camera_lock ? "Locking…" : "Unlocking…"];
      detail = session.camera_lock ? "The phone is measuring the light." : "";
    } else {
      badge = LOCK_BADGES[report.state] || LOCK_BADGES.auto;
      if (report.message) {
        detail = report.message;
      } else if (report.state === "locked") {
        const held = (report.held || []).join(" and ");
        const notHeld = (report.unsupported || []).length
          ? ` This phone cannot lock ${report.unsupported.join(" or ")}.`
          : "";
        const values = exposureText(report.settings || {});
        detail = `Holding ${held}${values ? ` (${values})` : ""}.${notHeld}`;
      }
    }
    $("#cp-lock-badge").attr("class", `badge ${badge[0]}`).text(badge[1]);
    $("#cp-lock-detail").text(detail);
    $("#cp-lock").prop("disabled", pending).find("span").text(
      session.camera_lock ? "Lock again" : "Lock brightness and colour"
    );
    $("#cp-unlock").toggleClass("d-none", !session.camera_lock).prop("disabled", pending);
  }

  function zoomedIn() {
    return localStorage.getItem(ZOOM_KEY) === "full";
  }

  // Shows the photo at its real pixel size, centred on a point given as
  // fractions of its width and height.
  function setZoom(full, fx = 0.5, fy = 0.5) {
    localStorage.setItem(ZOOM_KEY, full ? "full" : "fit");
    const frame = document.getElementById("cp-review-frame");
    const image = document.getElementById("cp-review-image");
    if (!frame || !image) {
      return;
    }
    frame.classList.toggle("is-full", full);
    $("#cp-zoom")
      .attr("aria-pressed", String(full))
      .find("span")
      .text(full ? "Fit" : "Full size");
    $("#cp-zoom i").attr("class", full ? "bi bi-zoom-out" : "bi bi-zoom-in");
    if (full) {
      frame.scrollLeft = fx * image.clientWidth - frame.clientWidth / 2;
      frame.scrollTop = fy * image.clientHeight - frame.clientHeight / 2;
    }
  }

  function render() {
    const { session, capture } = state;
    const status = session ? session.status : "none";
    const connected = status === "connected";
    const active = ["waiting", "join_requested", "connected"].includes(status);
    const inProgress = capture && ["requested", "taking"].includes(capture.status);

    $("#cp-badge")
      .attr("class", `badge ${BADGES[status] || "text-bg-secondary"}`)
      .text(session ? session.status_label : "No phone connected");
    $("#cp-start").text(session ? "Start new session" : "Connect phone");
    $("#cp-end").toggleClass("d-none", !active);

    $("#cp-join").toggleClass("d-none", status !== "waiting");
    if (status === "waiting") {
      $("#cp-join-url").text(session.join_url);
      $("#cp-warning").toggleClass("d-none", !session.localhost_warning);
      const $qr = $("#cp-qr");
      if ($qr.attr("data-for") !== String(session.id)) {
        $qr.attr({ src: session.qr_url, "data-for": session.id });
      }
    }

    $("#cp-request").toggleClass("d-none", status !== "join_requested");
    if (status === "join_requested") {
      $("#cp-user-agent").text(session.phone_user_agent || "Unknown phone");
    }

    const info = session && session.camera_info && session.camera_info.label;
    const details = [];
    if (connected) {
      details.push(lastSeen(session));
      if (info) {
        details.push(`Camera: ${info}`);
      }
    }
    if (connected && session.camera_lock) {
      details.push("Brightness and colour locked");
    }
    $("#cp-details").text(details.filter(Boolean).join(" · "));
    renderLock(session || {}, connected);
    $("#cp-test-take").prop("disabled", !connected || !!inProgress);
    $("#cp-test-waiting").toggleClass("d-none", !inProgress);
    const cameraError = session ? session.camera_error : "";
    $("#cp-camera-error").text(cameraError).toggleClass("d-none", !cameraError);

    $("#cp-take-row").toggleClass("d-none", !connected && !inProgress);
    $("#cp-take")
      .toggleClass("d-none", !!inProgress)
      .prop("disabled", !connected || (!!capture && capture.status !== "failed"));
    $("#cp-waiting").toggleClass("d-none", !inProgress);

    const failed = capture && capture.status === "failed";
    $("#cp-failed").toggleClass("d-none", !failed).text(failed ? capture.error || "The photo failed." : "");

    const received = capture && capture.status === "received";
    $("#cp-review").toggleClass("d-none", !received);
    if (received) {
      if (reviewCaptureId !== capture.id) {
        reviewCaptureId = capture.id;
        $("#cp-title").val("");
      }
      // The URL changes when the photo is rotated.
      if (reviewFileUrl !== capture.file_url) {
        reviewFileUrl = capture.file_url;
        $("#cp-review-image").attr("src", capture.file_url);
      }
      $("#cp-review-meta").text(
        `${capture.width} × ${capture.height} px · ${formatSize(capture.size)} · ${METHODS[capture.method] || capture.method}`
      );
      $("#cp-review-rotated")
        .toggleClass("d-none", !capture.rotation)
        .text(`Turned ${capture.rotation * 90}° clockwise. The next photo will be turned the same way.`);
      $("#cp-review-warning").toggleClass("d-none", capture.method !== "video_frame");
    } else {
      reviewCaptureId = null;
      reviewFileUrl = null;
    }
  }

  function wantsPolling() {
    const { session, capture } = state;
    const active = session && ["waiting", "join_requested", "connected"].includes(session.status);
    const inProgress = capture && ["requested", "taking"].includes(capture.status);
    return active || inProgress;
  }

  async function refresh() {
    clearTimeout(pollTimer);
    if (polling) {
      return;
    }
    polling = true;
    try {
      const result = await fetchJSON(stateUrl, { method: "GET", data: itemId ? { item: itemId } : {} });
      if (result.ok && result.data) {
        state = result.data;
        render();
      }
    } catch (error) {
      // fetchJSON already reported the failure; keep polling.
    } finally {
      polling = false;
    }
    if (wantsPolling()) {
      pollTimer = setTimeout(refresh, POLL_DELAY_MS);
    }
  }

  // Disables the button while its request runs, then refreshes the panel.
  async function act(button, url, data) {
    const $button = $(button);
    if ($button.prop("disabled")) {
      return null;
    }
    $button.prop("disabled", true);
    let result = null;
    try {
      result = await fetchJSON(url, { method: "POST", data: data || {} });
      if (!result.ok && result.data && result.data.error) {
        showMessage(result.data.error, "error");
      }
    } catch (error) {
      // fetchJSON already reported the failure.
    }
    $button.prop("disabled", false);
    await refresh();
    return result;
  }

  $("#cp-start").on("click", async function () {
    const result = await act(this, startUrl);
    if (result && result.ok) {
      $("#cp-qr").attr("data-for", "");
      await refresh();
    }
  });
  $("#cp-end").on("click", function () {
    act(this, state.session.end_url);
  });
  $("#cp-allow").on("click", function () {
    act(this, state.session.approve_url);
  });
  $("#cp-deny").on("click", function () {
    act(this, state.session.deny_url);
  });
  $("#cp-take").on("click", function () {
    act(this, createUrl);
  });
  $("#cp-retake").on("click", function () {
    act(this, state.capture.retake_url);
  });
  $("#cp-rotate-left").on("click", function () {
    act(this, state.capture.rotate_url, { direction: "anticlockwise" });
  });
  $("#cp-rotate-right").on("click", function () {
    act(this, state.capture.rotate_url, { direction: "clockwise" });
  });
  $("#cp-lock").on("click", function () {
    act(this, state.session.lock_url, { locked: "true" });
  });
  $("#cp-unlock").on("click", function () {
    act(this, state.session.lock_url, { locked: "false" });
  });
  $("#cp-test-take").on("click", function () {
    act(this, testUrl);
  });
  $("#cp-zoom").on("click", function () {
    setZoom(!zoomedIn());
  });
  $("#cp-review-image")
    .on("click", function (event) {
      if (zoomedIn()) {
        setZoom(false);
      } else {
        setZoom(true, event.offsetX / this.clientWidth, event.offsetY / this.clientHeight);
      }
    })
    .on("load", function () {
      setZoom(zoomedIn());
    });
  $("#cp-discard").on("click", function () {
    act(this, state.capture.discard_url);
  });
  $("#cp-accept").on("click", async function () {
    const result = await act(this, state.capture.accept_url, { title: $("#cp-title").val() });
    if (result && result.ok && result.data.photo) {
      window.addPhotoToList(result.data.photo);
    }
  });

  refresh();
})();
