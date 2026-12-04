/* Phone camera page: joins a capture session and takes photos on request. */
(function () {
  "use strict";

  const POLL_DELAY_MS = 1000;
  const UPLOAD_ATTEMPTS = 3;
  const NIL_ID = "00000000-0000-0000-0000-000000000000";

  const root = document.getElementById("phone");
  const data = root.dataset;
  const tokenKey = `heirloom-phone-token:${data.joinToken}`;
  const video = document.getElementById("phone-video");
  let phoneToken = null;
  let stream = null;
  let imageCapture = null;
  let photoCapabilities = null;
  let wakeLock = null;
  let busy = false;
  let stopped = false;
  let cameraStarted = false;

  function say(text) {
    document.getElementById("phone-status").textContent = text;
  }

  function problem(text) {
    const el = document.getElementById("phone-problem");
    el.textContent = text || "";
    el.classList.toggle("d-none", !text);
  }

  function urlFor(template, id) {
    return template.replace(NIL_ID, id);
  }

  // Plain fetch: the shared helper shows a toast on every network failure,
  // which would be noisy when polling over weak Wi-Fi.
  function api(url, options = {}) {
    const headers = new Headers(options.headers);
    if (phoneToken) {
      headers.set("X-Phone-Token", phoneToken);
    }
    // no-store also skips any 410 cached before the server sent no-store.
    return fetch(url, { ...options, headers, credentials: "same-origin", cache: "no-store" });
  }

  async function readJSON(response) {
    try {
      return await response.json();
    } catch (error) {
      return {};
    }
  }

  function stopEverything(message) {
    stopped = true;
    if (stream) {
      stream.getTracks().forEach((track) => track.stop());
      stream = null;
    }
    if (wakeLock) {
      wakeLock.release().catch(() => {});
      wakeLock = null;
    }
    video.classList.add("d-none");
    say(message);
  }

  function describeCameraError(error) {
    switch (error && error.name) {
      case "NotAllowedError":
        return (
          "Camera access is blocked. In Chrome, tap the icon beside the address, " +
          "choose Permissions or Site settings, allow the Camera, then reload this page."
        );
      case "NotFoundError":
        return "No camera was found on this phone.";
      case "NotReadableError":
        return "The camera is in use by another app. Close other apps that use the camera and reload.";
      default:
        return `The camera could not start (${(error && error.name) || "unknown error"}).`;
    }
  }

  function describeCapabilities(caps) {
    const out = {};
    for (const key in caps) {
      const value = caps[key];
      if (value && typeof value === "object" && !Array.isArray(value)) {
        out[key] = { min: value.min, max: value.max, step: value.step };
      } else {
        out[key] = value;
      }
    }
    return out;
  }

  async function reportStatus(payload) {
    try {
      await api(data.statusUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } catch (error) {
      // The next camera change reports again; polling shows connectivity.
    }
  }

  async function requestWakeLock() {
    if (!("wakeLock" in navigator)) {
      document.getElementById("phone-wake").classList.remove("d-none");
      return;
    }
    try {
      wakeLock = await navigator.wakeLock.request("screen");
    } catch (error) {
      document.getElementById("phone-wake").classList.remove("d-none");
    }
  }

  async function startCamera() {
    cameraStarted = true;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 4096 },
          height: { ideal: 3072 },
        },
      });
    } catch (error) {
      const message = describeCameraError(error);
      problem(message);
      reportStatus({ camera_error: message });
      return;
    }
    video.srcObject = stream;
    video.classList.remove("d-none");
    const track = stream.getVideoTracks()[0];
    if ("ImageCapture" in window) {
      imageCapture = new ImageCapture(track);
      try {
        photoCapabilities = await imageCapture.getPhotoCapabilities();
      } catch (error) {
        photoCapabilities = null;
      }
    }
    problem("");
    reportStatus({
      camera_error: "",
      camera_info: {
        label: track.label,
        photo_capabilities: photoCapabilities ? describeCapabilities(photoCapabilities) : null,
      },
    });
    requestWakeLock();
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && stream && !stopped) {
      requestWakeLock();
    }
  });

  async function grabVideoFrame() {
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0);
    // PNG avoids lossy recompression of the fallback frame.
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    if (!blob) {
      throw new Error("Could not encode the video frame.");
    }
    return { blob, method: "video_frame" };
  }

  async function takePicture() {
    if (imageCapture) {
      const options = {};
      if (photoCapabilities && photoCapabilities.imageWidth && photoCapabilities.imageHeight) {
        options.imageWidth = photoCapabilities.imageWidth.max;
        options.imageHeight = photoCapabilities.imageHeight.max;
      }
      try {
        return { blob: await imageCapture.takePhoto(options), method: "image_capture" };
      } catch (error) {
        // Fall through to the default photo settings.
      }
      try {
        return { blob: await imageCapture.takePhoto(), method: "image_capture_default" };
      } catch (error) {
        // Fall through to a video frame.
      }
    }
    return grabVideoFrame();
  }

  async function imageSize(blob) {
    try {
      const bitmap = await createImageBitmap(blob);
      const size = { width: bitmap.width, height: bitmap.height };
      bitmap.close();
      return size;
    } catch (error) {
      return { width: 0, height: 0 };
    }
  }

  async function sendPicture(id, picture, size) {
    let lastError = "Could not reach the laptop.";
    for (let attempt = 1; attempt <= UPLOAD_ATTEMPTS; attempt++) {
      const form = new FormData();
      form.append("image", picture.blob, "capture");
      form.append("width", size.width);
      form.append("height", size.height);
      form.append("method", picture.method);
      try {
        const response = await api(urlFor(data.uploadUrlTemplate, id), {
          method: "POST",
          body: form,
        });
        if (response.ok) {
          return null;
        }
        // The server answered, so retrying will not help.
        return (await readJSON(response)).error || `The laptop refused the photo (${response.status}).`;
      } catch (error) {
        lastError = "Could not reach the laptop to send the photo.";
      }
    }
    return lastError;
  }

  async function reportCaptureError(id, message) {
    try {
      await api(urlFor(data.errorUrlTemplate, id), {
        method: "POST",
        body: new URLSearchParams({ error: message }),
      });
    } catch (error) {
      // The laptop will time the request out.
    }
  }

  async function handleCapture(id) {
    busy = true;
    try {
      const started = await api(urlFor(data.startUrlTemplate, id), { method: "POST" });
      if (!started.ok) {
        return;
      }
      say("Taking photo…");
      let picture;
      try {
        picture = await takePicture();
      } catch (error) {
        await reportCaptureError(id, "The phone could not take the photo.");
        say("Could not take the photo.");
        return;
      }
      say("Sending…");
      const size = await imageSize(picture.blob);
      const failure = await sendPicture(id, picture, size);
      if (failure) {
        problem(failure);
        await reportCaptureError(id, failure);
        say("The photo was not sent.");
      } else {
        problem("");
        say("Sent");
        setTimeout(() => {
          if (!busy && !stopped) {
            say("Ready");
          }
        }, 2000);
      }
    } finally {
      busy = false;
    }
  }

  async function poll() {
    if (stopped) {
      return;
    }
    try {
      const response = await api(data.pollUrl);
      const body = await readJSON(response);
      if (response.status === 410) {
        stopEverything(
          body.state === "denied"
            ? "The laptop did not allow this phone. Ask the operator to start a new session."
            : "This session has ended or was disconnected. Ask the operator to start a new one."
        );
        sessionStorage.removeItem(tokenKey);
        return;
      }
      if (response.status === 403) {
        stopEverything("This phone is no longer recognised. Scan the code again.");
        sessionStorage.removeItem(tokenKey);
        return;
      }
      if (response.ok) {
        if (body.state === "join_requested") {
          say("Waiting for approval…");
        } else if (body.state === "connected") {
          if (!cameraStarted) {
            say("Connected. Starting the camera…");
            await startCamera();
          }
          if (!busy) {
            if (body.capture_id) {
              handleCapture(body.capture_id);
            } else if (stream && document.getElementById("phone-status").textContent.startsWith("Connected")) {
              say("Ready");
            }
          }
        }
      }
    } catch (error) {
      if (!busy) {
        say("Reconnecting…");
      }
    }
    setTimeout(poll, POLL_DELAY_MS);
  }

  async function join() {
    phoneToken = sessionStorage.getItem(tokenKey);
    if (phoneToken) {
      return true;
    }
    let response;
    try {
      response = await fetch(data.joinUrl, {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
      });
    } catch (error) {
      say("Could not reach the laptop. Check that both are on the same Wi-Fi.");
      return false;
    }
    const body = await readJSON(response);
    if (!response.ok) {
      say(body.error || "Could not join the session.");
      return false;
    }
    phoneToken = body.phone_token;
    sessionStorage.setItem(tokenKey, phoneToken);
    return true;
  }

  async function main() {
    if (data.sessionOver === "true") {
      say("This session has ended; ask the operator to start a new one.");
      return;
    }
    if (!window.isSecureContext) {
      say("The camera is not available on this page yet.");
      document.getElementById("phone-origin").textContent = window.location.origin;
      document.getElementById("phone-insecure").classList.remove("d-none");
      return;
    }
    if (await join()) {
      say("Waiting for approval…");
      poll();
    }
  }

  main();
})();
