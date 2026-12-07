(() => {
  const form = document.getElementById("interview-form");
  if (!form) return;

  const config = window.HIREMIND_INTERVIEW || {};
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const mediaConsent = document.getElementById("media-consent");
  const cameraPreview = document.getElementById("camera-preview");
  const screenPreview = document.getElementById("screen-preview");
  const cameraStatus = document.getElementById("camera-status");
  const microphoneStatus = document.getElementById("microphone-status");
  const deviceStatus = document.getElementById("device-status");
  const speechStatus = document.getElementById("speech-status");
  const cameraDevice = document.getElementById("camera-device");
  const microphoneDevice = document.getElementById("microphone-device");
  const cameraStart = document.getElementById("camera-start");
  const cameraStop = document.getElementById("camera-stop");
  const cameraRestart = document.getElementById("camera-restart");
  const microphoneStart = document.getElementById("microphone-start");
  const microphoneStop = document.getElementById("microphone-stop");
  let cameraStream = null;
  let microphoneStream = null;
  let screenStream = null;
  let activeRecognition = null;
  let hiddenAt = null;
  let blurredAt = null;
  let seconds = 30 * 60;

  const timer = document.getElementById("timer");
  const timerInterval = window.setInterval(() => {
    seconds = Math.max(0, seconds - 1);
    if (timer) timer.textContent = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
  }, 1000);

  async function report(event, durationMs = 0) {
    const browserEvents = new Set(["tab-hidden", "tab-visible", "window-blur", "window-focus", "copy", "paste", "fullscreen-exit"]);
    const deviceEvents = new Set([
      "camera-connected", "camera-disabled", "camera-ended", "camera-error",
      "microphone-connected", "microphone-disabled", "microphone-ended", "microphone-error",
      "screen-share-started", "screen-share-ended", "screen-share-error",
    ]);
    if (browserEvents.has(event) && !config.browserMonitoring) return;
    if (deviceEvents.has(event) && !config.deviceStatusMonitoring) return;
    const body = new URLSearchParams({
      event,
      interview_id: String(config.interviewId),
      duration_ms: String(Math.max(0, Math.min(3_600_000, Math.round(durationMs)))),
      csrf_token: csrf,
    });
    try {
      const response = await fetch("/interviews/events", {
        method: "POST",
        headers: {"Content-Type": "application/x-www-form-urlencoded"},
        body,
      });
      if (!response.ok) deviceStatus.textContent = "An optional interview review indicator could not be saved.";
    } catch {
      deviceStatus.textContent = "An optional interview review indicator could not be saved because the connection was interrupted.";
    }
  }

  function setCameraStatus(status, detail = "") {
    cameraStatus.textContent = status;
    if (detail) deviceStatus.textContent = detail;
  }

  function setMicrophoneStatus(status, detail = "") {
    microphoneStatus.textContent = status;
    if (detail) deviceStatus.textContent = detail;
  }

  async function refreshDevices() {
    if (!navigator.mediaDevices?.enumerateDevices) return;
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      const populate = (select, kind, label) => {
        const selected = select.value;
        select.replaceChildren(new Option(`Default ${label}`, ""));
        devices.filter(device => device.kind === kind).forEach((device, index) => {
          select.add(new Option(device.label || `${label} ${index + 1}`, device.deviceId));
        });
        if ([...select.options].some(option => option.value === selected)) select.value = selected;
        select.disabled = !devices.some(device => device.kind === kind);
      };
      populate(cameraDevice, "videoinput", "camera");
      populate(microphoneDevice, "audioinput", "microphone");
    } catch {
      deviceStatus.textContent = "Unable to list available camera and microphone devices.";
    }
  }

  function permissionError(error, kind) {
    if (error.name === "NotAllowedError" || error.name === "PermissionDeniedError") {
      return {status: "Permission Denied", message: `Allow ${kind} access in Chrome site settings, then try again.`};
    }
    if (error.name === "NotFoundError" || error.name === "DevicesNotFoundError") {
      return {status: "Not Available", message: `No ${kind} was found. Connect a device or select another one.`};
    }
    if (error.name === "NotReadableError" || error.name === "TrackStartError") {
      return {status: "Camera Error", message: `The ${kind} is busy or unavailable. Close other apps using it and retry.`};
    }
    return {status: "Camera Error", message: `Could not start the selected ${kind}. Check browser permissions and device settings.`};
  }

  async function openMedia(kind) {
    if (!mediaConsent.checked) {
      deviceStatus.textContent = "Select the device consent checkbox before requesting camera or microphone access.";
      return false;
    }
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      const message = "Camera and microphone access requires a supported browser on HTTPS or localhost. You can still type answers.";
      if (kind === "camera") setCameraStatus("Not Available", message);
      else setMicrophoneStatus("Not Available", message);
      return false;
    }

    const isCamera = kind === "camera";
    const select = isCamera ? cameraDevice : microphoneDevice;
    const oldStream = isCamera ? cameraStream : microphoneStream;
    const constraints = isCamera
      ? {video: select.value ? {deviceId: {exact: select.value}} : true, audio: false}
      : {video: false, audio: select.value ? {deviceId: {exact: select.value}} : true};
    try {
      const nextStream = await navigator.mediaDevices.getUserMedia(constraints);
      const track = nextStream.getTracks()[0];
      if (!track) throw new DOMException("No media track was returned.", "NotReadableError");
      oldStream?.getTracks().forEach(item => item.stop());
      if (isCamera) {
        cameraStream = nextStream;
        cameraPreview.srcObject = nextStream;
        cameraPreview.muted = true;
        cameraPreview.autoplay = true;
        cameraPreview.playsInline = true;
        let autoplayBlocked = false;
        try {
          await cameraPreview.play();
        } catch {
          autoplayBlocked = true;
        }
        setCameraStatus(
          "Connected",
          autoplayBlocked
            ? "Camera is connected. If the preview is paused, press play in the video."
            : "The live camera preview is displayed locally in this browser.",
        );
        report("camera-connected");
      } else {
        microphoneStream = nextStream;
        setMicrophoneStatus("Connected", "Microphone is available in this browser. HireMind does not record or upload audio.");
        report("microphone-connected");
      }
      track.addEventListener("ended", () => {
        if (isCamera && cameraStream === nextStream) {
          cameraStream = null;
          cameraPreview.srcObject = null;
          setCameraStatus("Not Available", "The camera disconnected. Reconnect it or continue by typing.");
          report("camera-ended");
        }
        if (!isCamera && microphoneStream === nextStream) {
          microphoneStream = null;
          setMicrophoneStatus("Not Available", "The microphone disconnected. Reconnect it or continue by typing.");
          report("microphone-ended");
        }
      }, {once: true});
      await refreshDevices();
      return true;
    } catch (error) {
      if (isCamera) {
        const issue = permissionError(error, "camera");
        setCameraStatus(issue.status, issue.message);
        report("camera-error");
      } else {
        const issue = permissionError(error, "microphone");
        setMicrophoneStatus(issue.status === "Camera Error" ? "Device Error" : issue.status, issue.message);
        report("microphone-error");
      }
      return false;
    }
  }

  function stopMedia(kind, reportDisabled = true) {
    const isCamera = kind === "camera";
    const stream = isCamera ? cameraStream : microphoneStream;
    stream?.getTracks().forEach(track => track.stop());
    if (isCamera) {
      cameraStream = null;
      cameraPreview.srcObject = null;
      setCameraStatus("Off");
      if (reportDisabled) report("camera-disabled");
    } else {
      microphoneStream = null;
      setMicrophoneStatus("Off");
      if (reportDisabled) report("microphone-disabled");
    }
  }

  cameraStart.addEventListener("click", () => openMedia("camera"));
  cameraStop.addEventListener("click", () => stopMedia("camera"));
  cameraRestart.addEventListener("click", () => openMedia("camera"));
  microphoneStart.addEventListener("click", () => openMedia("microphone"));
  microphoneStop.addEventListener("click", () => stopMedia("microphone"));
  cameraDevice.addEventListener("change", () => { if (cameraStream) openMedia("camera"); });
  microphoneDevice.addEventListener("change", () => { if (microphoneStream) openMedia("microphone"); });
  navigator.mediaDevices?.addEventListener?.("devicechange", refreshDevices);
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
    setCameraStatus("Not Available", "Camera access requires HTTPS or localhost in a supported browser.");
    setMicrophoneStatus("Not Available");
  } else {
    refreshDevices();
  }

  const screenButton = document.getElementById("screen-share-start");
  const screenStop = document.getElementById("screen-share-stop");
  const screenStatus = document.getElementById("screen-share-status");
  if (screenButton && navigator.mediaDevices?.getDisplayMedia) {
    screenButton.addEventListener("click", async () => {
      try {
        screenStream = await navigator.mediaDevices.getDisplayMedia({video: true, audio: false});
        screenPreview.srcObject = screenStream;
        screenPreview.hidden = false;
        screenStatus.textContent = "Sharing preview is local only. HR does not receive or record your screen.";
        screenButton.hidden = true;
        screenStop.hidden = false;
        report("screen-share-started");
        screenStream.getVideoTracks()[0]?.addEventListener("ended", stopScreenShare, {once: true});
      } catch (error) {
        screenStatus.textContent = error.name === "NotAllowedError"
          ? "Screen sharing was cancelled or permission was denied."
          : "Screen sharing is not available in this browser.";
        report("screen-share-error");
      }
    });
    screenStop.addEventListener("click", stopScreenShare);
  } else if (screenButton) {
    screenButton.disabled = true;
    screenStatus.textContent = "Screen sharing is not supported in this browser.";
  }

  function stopScreenShare() {
    if (!screenStream) return;
    screenStream.getTracks().forEach(track => track.stop());
    screenStream = null;
    screenPreview.srcObject = null;
    screenPreview.hidden = true;
    screenButton.hidden = false;
    screenStop.hidden = true;
    screenStatus.textContent = "Screen sharing stopped.";
    report("screen-share-ended");
  }

  document.getElementById("test-speaker").addEventListener("click", () => {
    if (!("speechSynthesis" in window)) {
      deviceStatus.textContent = "Speaker test is unavailable because text-to-speech is not supported by this browser.";
      return;
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance("HireMind audio check. If you can hear this, your speakers are working.");
    utterance.volume = Number(document.getElementById("speaker-volume").value);
    utterance.onerror = event => { deviceStatus.textContent = `Speaker test failed: ${event.error}.`; };
    utterance.onend = () => { deviceStatus.textContent = "Speaker test finished."; };
    window.speechSynthesis.speak(utterance);
  });

  document.querySelectorAll(".speak-question").forEach(button => button.addEventListener("click", () => {
    if (!("speechSynthesis" in window)) {
      speechStatus.textContent = "Text-to-speech is not supported in this browser.";
      return;
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(button.dataset.text);
    utterance.onerror = event => { speechStatus.textContent = `Question playback failed: ${event.error}.`; };
    window.speechSynthesis.speak(utterance);
  }));

  function stopRecognition(status = "Speech recognition stopped.") {
    const recognition = activeRecognition;
    activeRecognition = null;
    if (recognition) {
      try {
        recognition.stop();
      } catch {
        recognition.abort();
      }
    }
    speechStatus.textContent = status;
    document.querySelectorAll(".speech-button").forEach(button => {
      button.disabled = false;
      button.textContent = "Dictate answer";
    });
  }

  document.querySelectorAll(".speech-button").forEach(button => button.addEventListener("click", () => {
    if (activeRecognition) {
      stopRecognition();
      return;
    }
    if (!mediaConsent.checked) {
      speechStatus.textContent = "Select the device consent checkbox before using browser speech recognition.";
      return;
    }
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      speechStatus.textContent = "Speech recognition is not supported in this browser. Type your answer instead.";
      return;
    }
    const answer = document.getElementById(button.dataset.target);
    const recognition = new Recognition();
    let nextResultIndex = 0;
    let previousFinal = "";
    recognition.lang = navigator.language || "en-US";
    recognition.continuous = true;
    recognition.interimResults = true;
    activeRecognition = recognition;
    document.querySelectorAll(".speech-button").forEach(item => { item.disabled = item !== button; });
    button.textContent = "Stop dictation";
    recognition.onstart = () => {
      if (activeRecognition === recognition) speechStatus.textContent = "Listening… speak clearly, then stop dictation to review.";
    };
    recognition.onresult = event => {
      if (activeRecognition !== recognition) return;
      let interim = "";
      for (let index = nextResultIndex; index < event.results.length; index += 1) {
        const result = event.results[index];
        const transcript = result[0]?.transcript?.trim() || "";
        if (!result.isFinal) {
          interim = transcript;
          break;
        }
        nextResultIndex = index + 1;
        const normalized = transcript.toLocaleLowerCase().replace(/\s+/g, " ");
        if (!transcript || normalized === previousFinal) continue;
        answer.value = `${answer.value.trim()}${answer.value.trim() ? " " : ""}${transcript}`;
        previousFinal = normalized;
      }
      speechStatus.textContent = interim
        ? `Listening… ${interim}`
        : "Speech added to your answer. Review or edit it before submitting.";
    };
    recognition.onerror = event => {
      if (activeRecognition !== recognition) return;
      const messages = {
        "not-allowed": "Microphone permission was denied. Allow it in Chrome site settings or type your answer.",
        "no-speech": "No speech was detected. Try again or type your answer.",
        "audio-capture": "No microphone is available. Select another device or type your answer.",
        network: "The browser speech service is unavailable. You can type your answer.",
      };
      speechStatus.textContent = messages[event.error] || "Speech recognition stopped unexpectedly. Your answer remains editable.";
      activeRecognition = null;
      document.querySelectorAll(".speech-button").forEach(item => {
        item.disabled = false;
        item.textContent = "Dictate answer";
      });
    };
    recognition.onend = () => {
      if (activeRecognition !== recognition) return;
      activeRecognition = null;
      document.querySelectorAll(".speech-button").forEach(item => {
        item.disabled = false;
        item.textContent = "Dictate answer";
      });
      speechStatus.textContent = "Dictation ended. Review or edit the transcript before submitting.";
    };
    try {
      recognition.start();
    } catch {
      activeRecognition = null;
      document.querySelectorAll(".speech-button").forEach(item => {
        item.disabled = false;
        item.textContent = "Dictate answer";
      });
      speechStatus.textContent = "Speech recognition could not start. Type your answer instead.";
    }
  }));

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      hiddenAt = Date.now();
      report("tab-hidden");
    } else if (hiddenAt) {
      report("tab-visible", Date.now() - hiddenAt);
      hiddenAt = null;
    }
  });
  window.addEventListener("blur", () => {
    blurredAt = Date.now();
    report("window-blur");
  });
  window.addEventListener("focus", () => {
    if (blurredAt) {
      report("window-focus", Date.now() - blurredAt);
      blurredAt = null;
    }
  });
  document.addEventListener("copy", () => report("copy"));
  document.addEventListener("paste", () => report("paste"));
  let wasFullscreen = Boolean(document.fullscreenElement);
  document.addEventListener("fullscreenchange", () => {
    if (wasFullscreen && !document.fullscreenElement) report("fullscreen-exit");
    wasFullscreen = Boolean(document.fullscreenElement);
  });

  const questionCards = [...document.querySelectorAll(".question-card")];
  let currentQuestion = 0;
  const previousQuestion = document.getElementById("previous-question");
  const nextQuestion = document.getElementById("next-question");
  const questionProgress = document.getElementById("question-progress");
  function showQuestion(index) {
    currentQuestion = Math.max(0, Math.min(index, questionCards.length - 1));
    questionCards.forEach((card, cardIndex) => { card.hidden = cardIndex !== currentQuestion; });
    questionProgress.textContent = `Question ${currentQuestion + 1} of ${questionCards.length}`;
    previousQuestion.disabled = currentQuestion === 0;
    nextQuestion.disabled = currentQuestion === questionCards.length - 1;
  }
  if (questionCards.length) {
    showQuestion(0);
    previousQuestion.addEventListener("click", () => showQuestion(currentQuestion - 1));
    nextQuestion.addEventListener("click", () => showQuestion(currentQuestion + 1));
  }

  let devicesReleased = false;
  function releaseDevices() {
    if (devicesReleased) return;
    devicesReleased = true;
    window.clearInterval(timerInterval);
    stopRecognition("Interview ended; speech recognition stopped.");
    cameraStream?.getTracks().forEach(track => track.stop());
    microphoneStream?.getTracks().forEach(track => track.stop());
    screenStream?.getTracks().forEach(track => track.stop());
    cameraStream = null;
    microphoneStream = null;
    screenStream = null;
    cameraPreview.srcObject = null;
    screenPreview.srcObject = null;
    window.speechSynthesis?.cancel();
  }
  form.addEventListener("submit", releaseDevices);
  window.addEventListener("pagehide", releaseDevices, {once: true});
})();
