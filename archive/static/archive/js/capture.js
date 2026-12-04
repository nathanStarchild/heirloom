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
  const itemId = $panel.attr("data-item");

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
    $("#cp-details").text(details.filter(Boolean).join(" · "));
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
      const result = await fetchJSON(stateUrl, { method: "GET", data: { item: itemId } });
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
