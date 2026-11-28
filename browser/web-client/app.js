"use strict";

(() => {
  const editionSelect = document.getElementById("edition-select");
  const launchBtn = document.getElementById("launch-btn");
  const resetBtn = document.getElementById("reset-btn");
  const fullscreenBtn = document.getElementById("fullscreen-btn");
  const audioBtn = document.getElementById("audio-btn");
  const clipboardBtn = document.getElementById("clipboard-btn");
  const themeToggle = document.getElementById("theme-toggle");
  const statusBanner = document.getElementById("status-banner");
  const capabilityBadge = document.getElementById("capability-badge");
  const ttlCountdown = document.getElementById("ttl-countdown");
  const viewportShell = document.getElementById("viewport-shell");
  const viewportEmpty = document.getElementById("viewport-empty");
  const viewportActive = document.getElementById("viewport-active");
  const webrtcVideo = document.getElementById("webrtc-video");
  const novncFrame = document.getElementById("novnc-frame");
  const diagSessionId = document.getElementById("diag-session-id");
  const diagEdition = document.getElementById("diag-edition");
  const diagBackend = document.getElementById("diag-backend");
  const diagStreamUrl = document.getElementById("diag-stream-url");
  const diagNote = document.getElementById("diag-note");

  let activeSession = null;
  let heartbeatTimer = null;
  let countdownTimer = null;
  let remainingSeconds = 0;
  let audioEnabled = true;
  let clipboardEnabled = true;

  function formatDuration(totalSeconds) {
    const clamped = Math.max(0, Math.floor(totalSeconds));
    const mins = String(Math.floor(clamped / 60)).padStart(2, "0");
    const secs = String(clamped % 60).padStart(2, "0");
    return `${mins}:${secs}`;
  }

  function setStatus(message) {
    statusBanner.textContent = message;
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
    if (countdownTimer !== null) {
      clearInterval(countdownTimer);
      countdownTimer = null;
    }
  }

  function resetUiState(message) {
    clearTimers();
    activeSession = null;
    remainingSeconds = 0;
    ttlCountdown.textContent = "--:--";
    updateCapabilityBadge(null);

    launchBtn.disabled = false;
    editionSelect.disabled = false;
    resetBtn.disabled = true;
    fullscreenBtn.disabled = true;
    audioBtn.disabled = true;
    clipboardBtn.disabled = true;

    viewportEmpty.classList.remove("hidden");
    viewportActive.classList.add("hidden");
    webrtcVideo.classList.add("hidden");
    novncFrame.classList.add("hidden");
    novncFrame.removeAttribute("src");
    setStatus(message);
  }

  function applySessionView(session) {
    activeSession = session;
    remainingSeconds = Number(session.remaining_seconds || session.ttl_seconds || 0);
    ttlCountdown.textContent = formatDuration(remainingSeconds);
    updateCapabilityBadge(session);

    launchBtn.disabled = true;
    editionSelect.disabled = true;
    resetBtn.disabled = false;
    fullscreenBtn.disabled = false;
    audioBtn.disabled = !(session.capabilities && session.capabilities.audio);
    clipboardBtn.disabled = !(session.capabilities && session.capabilities.clipboard);

    viewportEmpty.classList.add("hidden");
    viewportActive.classList.remove("hidden");
    diagSessionId.textContent = session.session_id;
    diagEdition.textContent = session.edition;
    diagBackend.textContent = session.backend;
    diagStreamUrl.textContent = session.stream_url;

    if (session.backend === "novnc") {
      diagNote.textContent =
        "noVNC fallback selected: audio is unavailable and Wayland compositor animations run at reduced FPS.";
    } else {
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
      } catch (_err) {
        setStatus("Heartbeat interrupted; retrying...");
      }
    }, 30000);
  }

  async function launchSession() {
    launchBtn.disabled = true;
    setStatus("Provisioning ephemeral KVM CoW overlay...");
    try {
      const resp = await fetch("/api/v1/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ edition: editionSelect.value }),
      });
      const payload = await resp.json();
      if (!resp.ok) {
        launchBtn.disabled = false;
        setStatus(payload.message || `Failed to create session (HTTP ${resp.status}).`);
        return;
      }
      applySessionView(payload);
      setStatus(`Active ${payload.edition} session (${payload.backend}).`);
    } catch (_err) {
      launchBtn.disabled = false;
      setStatus("Could not reach Playground orchestrator.");
    }
  }

  async function terminateSession() {
    if (!activeSession) return;
    const { session_id: sid, token } = activeSession;
    resetBtn.disabled = true;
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
  resetBtn.addEventListener("click", terminateSession);
})();
