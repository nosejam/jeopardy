window.createClueTimer = function (element) {
  let deadline = null;
  let label = "";
  let interval = null;
  const labels = {
    open: "Buzzers open in",
    buzz: "Buzz in",
    respond: "Respond",
    auto_respond: "Respond",
    vote: "Vote",
    reveal: "Board in"
  };

  function draw() {
    const seconds = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
    element.textContent = label + " " + seconds + "s";
  }

  return function update(state) {
    clearInterval(interval);
    element.hidden = state.timer_remaining == null && !state.response_expired;
    if (state.response_expired) {
      element.textContent = "Time's up";
    } else if (!element.hidden) {
      label = labels[state.timer_phase] || "Time";
      deadline = performance.now() + state.timer_remaining * 1000;
      draw();
      interval = setInterval(() => {
        draw();
        if (performance.now() >= deadline) clearInterval(interval);
      }, 100);
    }
  };
};
