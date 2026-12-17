"use strict";

(() => {
  const editionSelect = document.getElementById("edition-select");
  const resolutionSelect = document.getElementById("resolution-select");
  const launchBtn = document.getElementById("launch-btn");
  const resetOverlayBtn = document.getElementById("reset-overlay-btn");
  const resetBtn = document.getElementById("reset-btn");
  const fullscreenBtn = document.getElementById("fullscreen-btn");
  const audioBtn = document.getElementById("audio-btn");
  const clipboardBtn = document.getElementById("clipboard-btn");
  const themeToggle = document.getElementById("theme-toggle");
  const statusBanner = document.getElementById("status-banner");
  const queueBanner = document.getElementById("queue-banner");
  const queuePosition = document.getElementById("queue-position");
  const maintenanceBanner = document.getElementById("maintenance-banner");
  const lifecycleBadge = document.getElementById("lifecycle-badge");
  const capabilityBadge = document.getElementById("capability-badge");
  const ttlCountdown = document.getElementById("ttl-countdown");
  const viewportShell = document.getElementById("viewport-shell");
  const viewportEmpty = document.getElementById("viewport-empty");
  const viewportActive = document.getElementById("viewport-active");
  const webrtcVideo = document.getElementById("webrtc-video");
  const novncFrame = document.getElementById("novnc-frame");
  const diagSessionId = document.getElementById("diag-session-id");
  const diagState = document.getElementById("diag-state");
  const diagEdition = document.getElementById("diag-edition");
  const diagResolution = document.getElementById("diag-resolution");
  const diagBackend = document.getElementById("diag-backend");
  const diagStreamUrl = document.getElementById("diag-stream-url");
  const diagNote = document.getElementById("diag-note");

  let activeSession = null;
  let heartbeatTimer = null;
  let queuePollTimer = null;
  let countdownTimer = null;
  let remainingSeconds = 0;
  let audioEnabled = true;
  let clipboardEnabled = true;
  let serviceDisabled = false;

  const STATE_LABELS = {
    requested: "Requested",
    queued: "Queued",
    allocating: "Allocating",
    booting: "Booting",
    ready: "Ready",
    active: "Active",
    idle: "Idle",
    resetting: "Resetting",
    expired: "Expired",
    terminating: "Terminating",
    destroyed: "Destroyed",
    failed: "Failed",
  };

  function generateIdempotencyKey() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return `pg-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
  }

  function formatDuration(totalSeconds) {
    const clamped = Math.max(0, Math.floor(totalSeconds));
    const mins = String(Math.floor(clamped / 60)).padStart(2, "0");
    const secs = String(clamped % 60).padStart(2, "0");
    return `${mins}:${secs}`;
  }

  function setStatus(message) {
    statusBanner.textContent = message;
  }

  function updateLifecycleBadge(state, qPos) {
    const key = String(state || "idle").toLowerCase();
    const label = STATE_LABELS[key] || key;
    if (key === "queued" && qPos) {
      lifecycleBadge.className = "badge badge-warn";
      lifecycleBadge.textContent = `Queued #${qPos}`;
      return;
    }
    if (key === "active" || key === "ready") {
      lifecycleBadge.className = "badge badge-ok";
    } else if (key === "resetting" || key === "allocating" || key === "booting" || key === "idle") {
      lifecycleBadge.className = "badge badge-warn";
    } else if (key === "failed" || key === "expired") {
      lifecycleBadge.className = "badge badge-danger";
    } else {
      lifecycleBadge.className = "badge badge-neutral";
    }
    lifecycleBadge.textContent = label;
  }

  function updateCapabilityBadge(session) {
    if (!session) {
      capabilityBadge.className = "badge badge-neutral";
      capabilityBadge.textContent = "Idle";
      return;
    }
    const caps = session.capabilities || {};
    if (session.backend === "webrtc" && caps.virgl_3d) {
      capabilityBadge.className = "badge badge-ok";
      capabilityBadge.textContent = `WebRTC ${caps.target_fps || 60} FPS + Opus + VirGL`;
    } else {
      capabilityBadge.className = "badge badge-warn";
      capabilityBadge.textContent = "noVNC Fallback (No Audio / Reduced FPS)";
    }
  }

  function clearTimers() {
    if (heartbeatTimer !== null) {
      clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
    if (queuePollTimer !== null) {
      clearInterval(queuePollTimer);
      queuePollTimer = null;
    }
    if (countdownTimer !== null) {
      clearInterval(countdownTimer);
      countdownTimer = null;
    }
  }

  function applyMaintenanceState(disabled) {
    serviceDisabled = Boolean(disabled);
    if (serviceDisabled) {
      maintenanceBanner.classList.remove("hidden");
      launchBtn.disabled = true;
      updateLifecycleBadge("disabled");
      lifecycleBadge.textContent = "Maintenance";
      lifecycleBadge.className = "badge badge-danger";
    } else {
      maintenanceBanner.classList.add("hidden");
      if (!activeSession) {
        launchBtn.disabled = false;
      }
    }
  }

  function resetUiState(message) {
    clearTimers();
    activeSession = null;
    remainingSeconds = 0;
    ttlCountdown.textContent = "--:--";
    updateCapabilityBadge(null);
    updateLifecycleBadge("destroyed");

    launchBtn.disabled = serviceDisabled;
    editionSelect.disabled = false;
    resolutionSelect.disabled = false;
    resetOverlayBtn.disabled = true;
    resetBtn.disabled = true;
    fullscreenBtn.disabled = true;
    audioBtn.disabled = true;
    clipboardBtn.disabled = true;

    queueBanner.classList.add("hidden");
    viewportEmpty.classList.remove("hidden");
    viewportActive.classList.add("hidden");
    webrtcVideo.classList.add("hidden");
    novncFrame.classList.add("hidden");
    novncFrame.removeAttribute("src");
    setStatus(message);
  }

  function applyQueuedView(session) {
    activeSession = session;
    clearTimers();

    launchBtn.disabled = true;
    editionSelect.disabled = true;
    resolutionSelect.disabled = true;
    resetOverlayBtn.disabled = true;
    resetBtn.disabled = false;
    fullscreenBtn.disabled = true;
    audioBtn.disabled = true;
    clipboardBtn.disabled = true;

    const qPos = session.queue_position || 1;
    queuePosition.textContent = `#${qPos}`;
    queueBanner.classList.remove("hidden");
    updateLifecycleBadge("queued", qPos);
    updateCapabilityBadge(session);
    ttlCountdown.textContent = "QUEUE";
    setStatus(`All VM slots are busy. You are #${qPos} in the queue.`);

    queuePollTimer = setInterval(async () => {
      if (!activeSession) return;
      try {
        const resp = await fetch(`/api/v1/sessions/${encodeURIComponent(activeSession.session_id)}`, {
          headers: { Authorization: `Bearer ${activeSession.token}` },
        });
        if (!resp.ok) {
          resetUiState("Queued session ended or expired.");
          return;
        }
        const updated = await resp.json();
        updated.token = activeSession.token;
        if (updated.state === "queued") {
          const nextPos = updated.queue_position || 1;
          queuePosition.textContent = `#${nextPos}`;
          updateLifecycleBadge("queued", nextPos);
        } else {
          queueBanner.classList.add("hidden");
          applySessionView(updated);
          setStatus(`Promoted from queue! ${updated.edition} session is now ${updated.state}.`);
        }
      } catch (_err) {
        setStatus("Queue status check interrupted; retrying...");
      }
    }, 3000);
  }

  function applySessionView(session) {
    if (session.state === "queued") {
      applyQueuedView(session);
      return;
    }
    activeSession = session;
    remainingSeconds = Number(session.remaining_seconds || session.ttl_seconds || 0);
    ttlCountdown.textContent = formatDuration(remainingSeconds);
    updateLifecycleBadge(session.state || "active", null);
    updateCapabilityBadge(session);
    queueBanner.classList.add("hidden");

    launchBtn.disabled = true;
    editionSelect.disabled = true;
    resolutionSelect.disabled = true;
    resetOverlayBtn.disabled = false;
    resetBtn.disabled = false;
    fullscreenBtn.disabled = false;
    audioBtn.disabled = !(session.capabilities && session.capabilities.audio);
    clipboardBtn.disabled = !(session.capabilities && session.capabilities.clipboard);

    viewportEmpty.classList.add("hidden");
    viewportActive.classList.remove("hidden");
    diagSessionId.textContent = session.session_id;
    diagState.textContent = session.state || "active";
    diagEdition.textContent = session.edition;
    const res = session.resolution || {};
    diagResolution.textContent = `${session.display_profile || "fhd"} (${res.width || 1920}x${res.height || 1080})`;
    diagBackend.textContent = session.backend;
    diagStreamUrl.textContent = session.stream_url || "-";

    if (session.backend === "novnc") {
      webrtcVideo.classList.add("hidden");
      if (session.stream_url) {
        novncFrame.src = session.stream_url;
        novncFrame.classList.remove("hidden");
      }
      diagNote.textContent =
        "noVNC fallback selected: audio is unavailable and Wayland compositor animations run at reduced FPS.";
    } else {
      novncFrame.classList.add("hidden");
      novncFrame.removeAttribute("src");
      if (session.stream_url) {
        webrtcVideo.classList.remove("hidden");
      }
      diagNote.textContent =
        "Session VM provisioned. Connect WebRTC signaling client to the endpoint above when streaming sidecar is active.";
    }

    clearTimers();
    countdownTimer = setInterval(() => {
      remainingSeconds -= 1;
      ttlCountdown.textContent = formatDuration(remainingSeconds);
      if (remainingSeconds <= 0) {
        resetUiState("Session TTL expired; ephemeral CoW overlay wiped.");
      }
    }, 1000);

    heartbeatTimer = setInterval(async () => {
      if (!activeSession) return;
      try {
        const resp = await fetch(`/api/v1/sessions/${encodeURIComponent(activeSession.session_id)}/heartbeat`, {
          method: "POST",
          headers: { Authorization: `Bearer ${activeSession.token}` },
        });
        if (!resp.ok) {
          resetUiState("Session ended on server.");
          return;
        }
        const data = await resp.json();
        remainingSeconds = Number(data.remaining_seconds || 0);
        ttlCountdown.textContent = formatDuration(remainingSeconds);
        updateLifecycleBadge(data.state || "active", null);
        diagState.textContent = data.state || "active";
      } catch (_err) {
        setStatus("Heartbeat interrupted; retrying...");
      }
    }, 30000);
  }

  async function refreshPlatformStatus() {
    try {
      const resp = await fetch("/api/v1/status");
      if (!resp.ok) return;
      const data = await resp.json();
      applyMaintenanceState(Boolean(data.disabled));
    } catch (_err) {
      // Non-fatal on initial load.
    }
  }

  async function launchSession() {
    if (serviceDisabled) return;
    launchBtn.disabled = true;
    updateLifecycleBadge("requested", null);
    setStatus("Provisioning ephemeral KVM CoW overlay...");
    try {
      const resp = await fetch("/api/v1/sessions", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": generateIdempotencyKey(),
        },
        body: JSON.stringify({
          edition: editionSelect.value,
          display_profile: resolutionSelect.value,
        }),
      });
      const payload = await resp.json();
      if (!resp.ok) {
        if (payload.error === "playground_disabled") {
          applyMaintenanceState(true);
        } else {
          launchBtn.disabled = false;
        }
        setStatus(payload.message || `Failed to create session (HTTP ${resp.status}).`);
        return;
      }
      applySessionView(payload);
      if (payload.state !== "queued") {
        setStatus(`Active ${payload.edition} session (${payload.backend}, ${payload.display_profile}).`);
      }
    } catch (_err) {
      launchBtn.disabled = serviceDisabled;
      setStatus("Could not reach Playground orchestrator.");
    }
  }

  async function resetVmOverlay() {
    if (!activeSession) return;
    resetOverlayBtn.disabled = true;
    updateLifecycleBadge("resetting", null);
    setStatus("Resetting ephemeral CoW overlay to clean snapshot...");
    try {
      const resp = await fetch(`/api/v1/sessions/${encodeURIComponent(activeSession.session_id)}/reset`, {
        method: "POST",
        headers: { Authorization: `Bearer ${activeSession.token}` },
      });
      const payload = await resp.json();
      if (!resp.ok) {
        resetOverlayBtn.disabled = false;
        setStatus(payload.message || "Failed to reset VM overlay.");
        return;
      }
      payload.token = activeSession.token;
      applySessionView(payload);
      setStatus("VM overlay reset complete. Session is ready.");
    } catch (_err) {
      resetOverlayBtn.disabled = false;
      setStatus("Error communicating with orchestrator during reset.");
    }
  }

  async function terminateSession() {
    if (!activeSession) return;
    const { session_id: sid, token } = activeSession;
    resetBtn.disabled = true;
    resetOverlayBtn.disabled = true;
    updateLifecycleBadge("terminating", null);
    setStatus("Terminating VM and wiping CoW overlay...");
    try {
      await fetch(`/api/v1/sessions/${encodeURIComponent(sid)}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
    } catch (_err) {
      // Ignore transport errors during teardown; local state still resets.
    }
    resetUiState("Session terminated and ephemeral overlay wiped.");
  }

  themeToggle.addEventListener("click", () => {
    const html = document.documentElement;
    const next = html.getAttribute("data-theme") === "day" ? "night" : "day";
    html.setAttribute("data-theme", next);
    themeToggle.textContent = next === "day" ? "Signal Night" : "Signal Day";
  });

  fullscreenBtn.addEventListener("click", () => {
    if (document.fullscreenElement) {
      document.exitFullscreen();
    } else if (viewportShell.requestFullscreen) {
      viewportShell.requestFullscreen();
    }
  });

  audioBtn.addEventListener("click", () => {
    audioEnabled = !audioEnabled;
    webrtcVideo.muted = !audioEnabled;
    audioBtn.textContent = audioEnabled ? "Audio: On" : "Audio: Muted";
  });

  clipboardBtn.addEventListener("click", () => {
    clipboardEnabled = !clipboardEnabled;
    clipboardBtn.textContent = clipboardEnabled ? "Clipboard: Sync" : "Clipboard: Off";
  });

  launchBtn.addEventListener("click", launchSession);
  resetOverlayBtn.addEventListener("click", resetVmOverlay);
  resetBtn.addEventListener("click", terminateSession);

  refreshPlatformStatus();
})();
