const joinPanel = document.getElementById("joinPanel");
const gamePanel = document.getElementById("gamePanel");
const joinForm = document.getElementById("joinForm");
const joinTeamList = document.getElementById("joinTeamList");
const nameInput = document.getElementById("nameInput");
const buzzButton = document.getElementById("buzzButton");
const normalPanel = document.getElementById("normalPanel");
const cluePicker = document.getElementById("cluePicker");
const cluePickerBoard = document.getElementById("cluePickerBoard");
const updateClueTimer = createClueTimer(document.getElementById("playerClueTimer"));
const finalPanel = document.getElementById("finalPanel");
const wagerForm = document.getElementById("wagerForm");
const answerForm = document.getElementById("answerForm");
const responseVote = document.getElementById("responseVote");
const voteButtons = document.getElementById("voteButtons");
let votingResponseNumber = null;
voteButtons.querySelectorAll("[data-vote]").forEach(button => {
  button.addEventListener("click", () => send({
    action: "vote_response", response_number: votingResponseNumber, correct: button.dataset.vote === "correct"
  }));
});
const gameBase = `/g/${window.JEOPARDY_GAME_CODE}`;
const playerIdKey = `jeopardyPlayerId:${window.JEOPARDY_GAME_CODE}`;
const playerNameKey = `jeopardyPlayerName:${window.JEOPARDY_GAME_CODE}`;
let socket = null;
let playerId = localStorage.getItem(playerIdKey) || "";
let playerName = localStorage.getItem(playerNameKey) || "";
let joined = false;
let joinPoll = null;
let joinError = "";
let lastState = null;
let openTimer = null;
let clockSamples = [];
const reconnect = roomReconnect(connect, event => {
  updateClueTimer({});
  if (event.code === 4004) showRoomUnavailable("This game has expired.");
  else showRoomUnavailable(joinError || "Connection lost. Reload to try again.");
});

nameInput.value = playerName;
if (playerName) connect();
else loadJoinTeams();

joinForm.addEventListener("submit", (event) => {
  event.preventDefault();
  playerName = nameInput.value.trim();
  playerId = "";
  localStorage.removeItem(playerIdKey);
  localStorage.setItem(playerNameKey, playerName);
  connect();
});

function buzz() {
  if (!buzzButton.disabled && lastState) {
    send({ action: "buzz", buzz_round: lastState.buzz_round });
  }
}

buzzButton.addEventListener("pointerdown", event => {
  if (event.isPrimary && event.button === 0) buzz();
});
// Preserve keyboard and assistive clicks without sending again on release.
buzzButton.addEventListener("click", event => {
  if (event.detail === 0 || !window.PointerEvent) buzz();
});

function syncClock() {
  send({ action: "clock_sync", sent: performance.now() });
}

function recordClockSample({sent, server}) {
  const now = performance.now();
  clockSamples.push({rtt: now - sent, offset: server - (sent + now) / 2});
  if (clockSamples.length > 6) clockSamples.shift();
  if (lastState?.timer_phase === "open") scheduleOpening(lastState);
  if (clockSamples.length < 3) syncClock();
}

setInterval(syncClock, 20000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    clockSamples = [];
    syncClock();
  }
});

function scheduleOpening(state) {
  clearTimeout(openTimer);
  if (state.opens_at_ms == null || !clockSamples.length ||
      state.locked_out.includes(playerId) || state.judged_respondents.includes(playerId)) return;

  // The shortest round trip is least affected by temporary network queues.
  const best = clockSamples.reduce((a, b) => a.rtt < b.rtt ? a : b);
  const delay = state.opens_at_ms - best.offset - performance.now();
  if (delay > 0) {
    openTimer = setTimeout(() => scheduleOpening(state), Math.ceil(delay));
    return;
  }
  updateClueTimer({});
  buzzButton.disabled = false;
  buzzButton.textContent = "BUZZ";
  document.getElementById("buzzMessage").textContent = "Buzzers are open";
}

wagerForm.addEventListener("submit", (event) => {
  event.preventDefault();
  send({ action: "final_wager", wager: document.getElementById("wagerInput").value || 0 });
});
answerForm.addEventListener("submit", (event) => {
  event.preventDefault();
  send({ action: "final_answer", answer: document.getElementById("finalAnswerInput").value || "" });
  document.getElementById("finalAnswerInput").value = "";
});

function connect() {
  if (!playerName) return;
  clearTimeout(joinPoll);
  joinError = "";
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  const params = new URLSearchParams({ name: playerName });
  if (playerId) params.set("player_id", playerId);
  socket = new WebSocket(`${protocol}://${location.host}${gameBase}/ws/player?${params}`);
  joinPanel.classList.add("hidden");
  gamePanel.classList.remove("hidden");
  joined = true;
  setConnection("Connecting");

  socket.onopen = () => {
    setConnection("Connected");
    clockSamples = [];
    syncClock();
  };
  socket.onclose = event => {
    clearTimeout(openTimer);
    lastState = null;
    buzzButton.disabled = true;
    setConnection("Disconnected");
    reconnect.disconnected(event);
  };
  socket.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "clock_sync") recordClockSample(message);
    if (message.type === "joined") {
      playerId = message.player_id;
      localStorage.setItem(playerIdKey, playerId);
    }
    if (message.type === "state") {
      reconnect.connected();
      render(message.state);
    }
    if (message.type === "error") {
      joinError = message.message;
      document.getElementById("buzzMessage").textContent = message.message;
    }
  };
}

async function loadJoinTeams() {
  try {
    const response = await fetch(`${gameBase}/api/state`, { cache: "no-store" });
    if (joined) return;
    if (response.status === 404) {
      showRoomUnavailable("This game has expired.");
      return;
    }
    if (!response.ok) throw new Error("Teams unavailable");
    const state = await response.json();
    renderJoinTeams(state.players || []);
  } catch {
    joinTeamList.innerHTML = `<p class="muted">Teams unavailable.</p>`;
  }
  if (!joined) joinPoll = setTimeout(loadJoinTeams, 2500);
}

function renderJoinTeams(players) {
  if (!players.length) {
    joinTeamList.innerHTML = '<p class="muted">No teams yet.</p>';
    return;
  }

  // Avoid replacing a button mid-tap when polling an unchanged roster.
  const buttons = joinTeamList.querySelectorAll("button");
  if (buttons.length === players.length && players.every((player, i) =>
    buttons[i].dataset.joinTeam === player.id && buttons[i].textContent === player.name
  )) return;

  joinTeamList.replaceChildren(...players.map(player => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.joinTeam = player.id;
    button.textContent = player.name;
    button.addEventListener("click", () => joinTeam(player.id, player.name));
    return button;
  }));
}

function joinTeam(teamId, teamName) {
  playerId = teamId;
  playerName = teamName;
  localStorage.setItem(playerIdKey, playerId);
  localStorage.setItem(playerNameKey, playerName);
  nameInput.value = playerName;
  connect();
}

function send(payload) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(payload));
}

function setConnection(text) {
  document.getElementById("connectionStatus").textContent = text;
}

function render(state) {
  const me = state.me || {};
  document.getElementById("playerName").textContent = me.name || playerName;
  document.getElementById("playerScore").textContent = me.score ?? 0;

  const isFinal = state.status === "final";
  cluePicker.classList.toggle("hidden", !state.can_pick_clue);
  if (state.can_pick_clue) renderCluePicker(state);
  normalPanel.classList.toggle("hidden", isFinal || state.can_pick_clue);
  finalPanel.classList.toggle("hidden", !isFinal);
  updateClueTimer(state);
  lastState = state;
  renderNormal(state);
  scheduleOpening(state);
  renderRevealedResponse(state);
  renderFinal(state);
}

function renderRevealedResponse(state) {
  const voting = state.timer_phase === "vote";
  const revealed = state.revealed_answer != null;
  votingResponseNumber = voting ? state.response_number : null;
  responseVote.classList.toggle("hidden", !revealed);
  buzzButton.hidden = revealed;
  if (!revealed) return;
  document.getElementById("votePrompt").textContent = state.can_vote
    ? "Did " + state.first_buzzer_name + " answer correctly?"
    : "Correct response";
  document.getElementById("voteResponse").textContent = state.revealed_answer;
  voteButtons.hidden = !state.can_vote;
  document.getElementById("voteStatus").hidden = !state.has_voted;
}

function renderCluePicker(state) {
  cluePickerBoard.replaceChildren();
  for (const [category, clues] of Object.entries(state.board)) {
    const remaining = clues.filter(clue => !clue.used);
    if (!remaining.length) continue;
    const row = document.createElement("section");
    const heading = document.createElement("h3");
    heading.textContent = category;
    row.append(heading);
    const values = document.createElement("div");
    values.className = "clue-picker-values";
    for (const clue of remaining) {
      const button = document.createElement("button");
      button.textContent = "$" + clue.value;
      button.setAttribute("aria-label", category + ", " + button.textContent);
      button.addEventListener("click", () => send({
        action: "select_clue", clue_id: clue.id, board_number: state.board_number
      }));
      values.append(button);
    }
    row.append(values);
    cluePickerBoard.append(row);
  }
  if (!cluePickerBoard.childElementCount) cluePickerBoard.textContent = "No clues left in this round.";
}

function renderNormal(state) {
  const clue = state.current_clue;
  document.getElementById("currentCategory").textContent = clue ? clue.category : "Waiting";
  document.getElementById("currentValue").textContent = clue && clue.value ? `$${clue.value}` : "";
  document.getElementById("currentClue").textContent = clue ? clue.clue : "Wait for the host to select a clue.";

  buzzButton.disabled = !state.eligible_to_buzz;
  buzzButton.textContent = state.eligible_to_buzz ? "BUZZ" : "WAIT";

  const message = document.getElementById("buzzMessage");
  if (state.revealed_answer != null) {
    message.textContent = "";
  } else if (state.first_buzzer === playerId) {
    message.textContent = "YOUR TEAM IS UP";
    buzzButton.textContent = "BUZZED";
  } else if (state.first_buzzer_name) {
    message.textContent = `${state.first_buzzer_name} IS UP`;
  } else if (state.locked_out && state.locked_out.includes(playerId)) {
    message.textContent = "Locked out for this clue";
  } else if (state.buzzer_open) {
    message.textContent = "Buzzers are open";
  } else {
    message.textContent = "Buzzers are closed";
  }
}

function renderFinal(state) {
  document.getElementById("finalCategory").textContent = state.final_category || "";
  const finalStatus = document.getElementById("finalStatus");
  wagerForm.classList.toggle("hidden", state.final_phase !== "wagers" || state.final_wager_submitted);
  answerForm.classList.toggle("hidden", state.final_phase !== "answers" || state.final_answer_submitted);
  if (state.final_phase === "wagers") {
    finalStatus.textContent = state.final_wager_submitted ? "Wager submitted." : "Enter your wager.";
  } else if (state.final_phase === "answers") {
    const clue = state.current_clue;
    document.getElementById("finalClueText").textContent = clue ? clue.clue : "";
    finalStatus.textContent = state.final_answer_submitted ? "Response submitted." : "Enter your response.";
  } else {
    finalStatus.textContent = "";
  }
}
