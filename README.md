# Jeopardy Game

A local-network Jeopardy-style game for a laptop host, projector display, and phones on the same Wi-Fi network. It uses FastAPI, WebSockets, plain HTML/CSS/JavaScript, and CSV clue data. Gameplay does not require Internet access or external services.

## Setup

1. Install Python dependencies:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. The default clue source is `data/jeopardy_clue_bank.csv`. You can also put another clue CSV in `data/` and point `config.json` at it. The configured file is the server startup default; an authenticated host can also load a different CSV from the host page for the current session.

3. Edit `config.json` if needed:

   ```json
   {
     "game_title": "Jeopardy Game",
     "host_pin": "2468",
     "question_csv": "data/jeopardy_clue_bank.csv"
   }
   ```

4. Start the server:

   ```bash
   python app.py
   ```

5. Open the printed URLs:

   - New projector or TV display: `http://YOUR_LOCAL_IP:8000/display`
   - Game-specific host controls: `http://YOUR_LOCAL_IP:8000/g/GAME_CODE/host`
   - Game-specific join page: `http://YOUR_LOCAL_IP:8000/g/GAME_CODE`

Opening `/display` creates a unique in-memory game room and redirects to `/g/GAME_CODE/display`. The display page shows a QR code for `/g/GAME_CODE`, where phones can choose to host or join as players. Only one host can claim each game.

For hosted deployments, set `PUBLIC_BASE_URL` so QR codes and join URLs use the public site instead of a detected LAN address:

```bash
PUBLIC_BASE_URL=https://your-app.example.com
```

When `PUBLIC_BASE_URL` is not set, the app keeps using the detected local network IP for laptop-hosted games.

## Render Blueprint

Use the root `render.yaml` with the GitHub `main` branch. For an existing
service, confirm its dashboard name matches the YAML service name and review
the sync plan for adoption of that service. Cancel if it proposes a duplicate.
The Blueprint matches the existing Free instance in Virginia. For a new service,
choose the desired plan explicitly and set `PUBLIC_BASE_URL` to the public HTTPS
origin. For an existing service verify that variable in the dashboard.

Keep one instance and one worker because game rooms live in process memory.
Deploy between games, as a restart clears active rooms. Use `/health` for
readiness checks without creating a game.

## Finding The Local IP

The app prints the detected local URL when it starts. If that address does not work, find the laptop IP manually:

```bash
hostname -I
```

Use the address on the same Wi-Fi network as the phones, usually something like `192.168.x.x` or `10.x.x.x`.

## Clue CSV Format

The server scans the configured CSV once at startup to index game IDs, categories,
values, and row locations. Rooms share that index and read their selected clues
from the CSV on demand. Restart the server after replacing or editing the file
so the index matches the new contents. Host uploads stay in memory in their own room.

The legacy sample CSV header is:

```csv
round,category,value,clue,answer,accepted_answers,daily_double
```

The clue bank format is also supported:

```csv
category,clue,correct_response,value,round,daily_double,game_id,clue_id
```

Supported rounds are:

- `Jeopardy`
- `Double Jeopardy`
- `Final Jeopardy`
- `J!`
- `DJ!`
- `FJ!`

Normal boards expect six categories with five clues each. Correct responses are only sent to the authenticated host page.

When the host selects `Random`, the app groups the loaded clue source by category, excludes categories without a full set of values, randomly chooses six categories, and randomly chooses one clue at each value. Fixed `game_id` selections use the clues from that game ID instead.

The bundled bank uses `data/mapped_finals.csv` for 6,262 fixed games. Random games draw from that pool. The 42 games in `data/unmatched_games.csv` draw from `data/original_finals.csv`. A final already present on a board takes precedence. Custom CSVs use only their own clues.

The mapping uses the bundled bank's game IDs. To recover air dates, we matched normalized regular clues against dated regular-round metadata from [robworks-software](https://huggingface.co/datasets/robworks-software/jeopardy-clues), using unique matches within each source. Each match had at least 10 supporting clues, except game 5500 where all seven matched. Each date maps to one game. The tab-separated `all_final_jeopardy.csv` supplied 6,222 finals. The smaller `final_jeopardy.csv` supplied 40 additional categories and responses. Those prompts relied on missing media and have text adaptations marked `text_adapted=true`. The smaller file's game IDs use a different numbering scheme. Neither raw file is required at runtime.

Host-uploaded CSVs are parsed in memory for that game room and are not written to disk. Restarting the server returns new games to the configured default clue source.

## Teams

The default limit is 24 teams per room. Phones joining an existing team share
its slot. A room expires after 30 minutes with every phone, host and display
disconnected. The server checks once per minute and discards the room's uploaded clues.

The first person on a team enters a display name to create it. Additional phones can join that same team from the join page by tapping the existing team name. Every phone on a team can buzz for the team. In Final Jeopardy, the first wager or response submitted by any team member locks that team’s entry.

## Buzzers

Phones sync their clocks with the server and receive the opening time in advance. Manual openings and rebounds after an incorrect response give phones 350 ms of advance notice. Keep the player page in the foreground during play. A tap counts on touch-down.

The first eligible buzz received by the server starts a 150 ms window. Each team that buzzes within that window gets one entry, regardless of how many phones or taps it uses. The server draws one team at random and then starts its response timer. The host can adjust **Time Settings → Tie window** from 0 to 1000 milliseconds. Set it to 0 to give the first buzz the turn.

## Running Tests

```bash
pytest
```

The tests cover CSV parsing, buzzer locking, buzz eligibility, scoring, reconnection, Daily Double scoring, and Final Jeopardy wagers.

## Development Simulation

You can simulate multiple players from one computer by opening several browser tabs or private/incognito windows at a game-specific join URL such as `/g/GAME_CODE`. Each browser profile gets its own stored team membership for that game.
