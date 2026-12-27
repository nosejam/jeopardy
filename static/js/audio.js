(function () {
  const AudioEngine = window.AudioContext || window.webkitAudioContext;
  if (!AudioEngine) return;
  const context = new AudioEngine();
  let muted = localStorage.getItem("jeopardyMuted") === "true";
  const enable = document.getElementById("enableSound");
  const files = {
    correct: "jeopardy-correct-answer",
    incorrect: "jeopardy-incorrect-answer",
    timeout: "jeopardy-timer-end"
  };
  if (enable) files.theme = "jeopardy-final-jeopardy-thinking-music";
  const buffers = {};
  for (const [key, file] of Object.entries(files)) {
    buffers[key] = fetch(`/sounds/${file}.mp3`)
      .then(response => {
        if (!response.ok) throw new Error(response.statusText);
        return response.arrayBuffer();
      })
      .then(data => context.decodeAudioData(data))
      .catch(() => {
        console.warn("Could not load sound:", file);
        return null;
      });
  }

  let musicPhase = null;
  let music = null;
  let effect = null;
  let enabled = false;

  function unlock() {
    if (context.state !== "running") context.resume().catch(() => {});
  }
  document.addEventListener("pointerdown", unlock);
  document.addEventListener("keydown", unlock);
  context.addEventListener("statechange", syncMusic);

  // Keep a pending playback cancellable while the MP3 is loading.
  function play(name, loop = false, volume = 1) {
    const source = context.createBufferSource();
    buffers[name].then(buffer => {
      if (!buffer || (source !== music && source !== effect)) return;
      source.buffer = buffer;
      source.loop = loop;
      const gain = context.createGain();
      gain.gain.value = volume;
      source.connect(gain).connect(context.destination);
      source.start();
    });
    return source;
  }

  function stop(source) {
    if (source?.buffer) source.stop();
    return null;
  }

  function syncMusic() {
    if (enable) enable.hidden = !enabled || muted || context.state === "running";
    if (!enabled || muted) {
      music = stop(music);
      effect = stop(effect);
    } else if (musicPhase && !music && context.state === "running") {
      // Retain the finished source until the phase changes so a broadcast
      // after the track ends cannot restart Final Jeopardy music.
      music = play("theme", musicPhase === "lobby", 0.55);
    }
  }

  function update(state, previous) {
    enabled = Boolean(state.sound_enabled);
    const phase = enable && (state.status === "lobby" || state.final_thinking) ? state.status : null;
    if (phase !== musicPhase) {
      music = stop(music);
      musicPhase = phase;
    }
    syncMusic();
    if (state.current_clue?.id !== previous.current_clue?.id || state.response_number !== previous.response_number) {
      effect = stop(effect);
    }
    if (enabled && !muted && context.state === "running" && previous.sound_event != null
        && state.sound_event !== previous.sound_event && buffers[state.sound_cue]) {
      effect = stop(effect);
      effect = play(state.sound_cue);
    }
  }

  window.JeopardyAudio = {
    update,
    setMuted(value) {
      muted = Boolean(value);
      localStorage.setItem("jeopardyMuted", String(muted));
      syncMusic();
    },
    isMuted: () => muted
  };
})();
