import asyncio
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

import app


def test_empty_room_expires_after_last_disconnect(monkeypatch):
    async def run():
        room = app.create_room()
        never_joined = app.create_room()
        now = room.empty_since
        monkeypatch.setattr(app, "monotonic", lambda: now)
        display = AsyncMock()
        await room.manager.add("display", display)
        now = never_joined.empty_since + app.ROOM_IDLE_SECONDS
        app.expire_rooms()
        assert never_joined.code not in app.ROOMS
        assert room.code in app.ROOMS
        await room.manager.remove("display", display)
        now += app.ROOM_IDLE_SECONDS - 1
        app.expire_rooms()
        assert room.code in app.ROOMS
        await room.manager.add("display", display)
        now += 2
        app.expire_rooms()
        assert room.code in app.ROOMS
        await room.manager.remove("display", display)
        now += app.ROOM_IDLE_SECONDS
        app.expire_rooms()
        assert room.code not in app.ROOMS

    asyncio.run(run())


def test_thirty_phones_share_team_slots_and_broadcast_one_winning_buzz():
    async def run():
        room = app.create_room()
        state = room.state
        phones = []
        for index in range(30):
            team_id = str(index % 24)
            team = state.add_or_update_player(team_id, team_id)
            phone = AsyncMock()
            await room.manager.add("player", phone, team.id)
            phones.append((team.id, phone))
        assert len(state.players) == 24
        with pytest.raises(ValueError, match="full"):
            state.add_or_update_player(None, "Extra")
        state.select_clue(next(c.id for c in state.clues.values() if not c.daily_double))
        state.open_buzzers()
        buzz = {"action": "buzz", "buzz_round": state.buzz_round}
        await app.handle_player_message(room, phones[0][0], {**buzz, "buzz_round": state.buzz_round - 1})
        assert not state.buzz_candidates
        await asyncio.gather(*(app.handle_player_message(room, pid, buzz) for pid, _ in phones))
        assert state.first_buzzer is None
        assert state.buzz_candidates == set(state.players)
        async with asyncio.timeout(2):
            while not all(phone.send_json.await_count for _, phone in phones):
                await asyncio.sleep(0.01)
        assert state.first_buzzer in state.players
        assert state.response_number == 1
        for pid, phone in phones:
            phone.send_json.assert_awaited_once()
            await room.manager.remove("player", phone, pid)
        assert room.empty_since is not None
        app.ROOMS.pop(room.code)

    asyncio.run(run())


@pytest.mark.parametrize("role", ["display", "host", "player"])
def test_expired_room_websocket_sends_terminal_close_code(role):
    with TestClient(app.app) as client:
        with client.websocket_connect(f"/g/missing-room/ws/{role}") as socket:
            with pytest.raises(WebSocketDisconnect) as error:
                socket.receive_text()
    assert error.value.code == 4004


CUSTOM_CSV = (
    "round,category,value,clue,answer,accepted_answers,daily_double\n"
    "Jeopardy,Custom Cat,100,Custom clue?,Custom response,,false\n"
)
GAME_ID_CSV = (
    "category,clue,correct_response,value,round,daily_double,game_id,clue_id\n"
    "Game One,One,One,200,J!,false,1,1\n"
    "Game Two,Two,Two,200,J!,false,2,1\n"
)


def authenticated_client() -> TestClient:
    client = TestClient(app.app)
    return client


def create_authenticated_room(client: TestClient) -> str:
    response = client.get("/display", follow_redirects=False)
    game_code = response.headers["location"].split("/")[2]
    login = client.post(
        f"/g/{game_code}/host/login",
        data={"pin": app.HOST_PIN},
        follow_redirects=False,
    )
    assert login.status_code == 303
    return game_code


def test_host_clue_upload_accepts_raw_csv_body():
    client = authenticated_client()
    game_code = create_authenticated_room(client)

    response = client.post(f"/g/{game_code}/host/clues", content=CUSTOM_CSV, headers={"content-type": "text/csv"})

    assert response.status_code == 200
    assert response.json()["clue_count"] == 1
    assert list(client.get(f"/g/{game_code}/api/state").json()["board"]) == ["Custom Cat"]


def test_host_clue_upload_accepts_multipart_csv_body():
    client = authenticated_client()
    game_code = create_authenticated_room(client)

    response = client.post(f"/g/{game_code}/host/clues", files={"file": ("custom.csv", CUSTOM_CSV, "text/csv")})

    assert response.status_code == 200
    assert response.json()["clue_count"] == 1
    assert list(client.get(f"/g/{game_code}/api/state").json()["board"]) == ["Custom Cat"]


def test_host_clue_upload_redirects_for_plain_html_form_submission():
    client = authenticated_client()
    game_code = create_authenticated_room(client)

    response = client.post(
        f"/g/{game_code}/host/clues",
        files={"file": ("custom.csv", CUSTOM_CSV, "text/csv")},
        headers={"accept": "text/html"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/g/{game_code}/host"
    assert list(client.get(f"/g/{game_code}/api/state").json()["board"]) == ["Custom Cat"]


def test_host_page_renders_loaded_game_id_options():
    client = authenticated_client()
    game_code = create_authenticated_room(client)
    client.post(f"/g/{game_code}/host/clues", content=GAME_ID_CSV, headers={"content-type": "text/csv"})

    response = client.get(f"/g/{game_code}/host")

    assert response.status_code == 200
    assert '<option value="1"' in response.text
    assert '<option value="2"' in response.text


def test_display_creates_unique_game_rooms_and_landing_has_role_choices():
    client = authenticated_client()

    first = client.get("/display", follow_redirects=False).headers["location"]
    second = client.get("/display", follow_redirects=False).headers["location"]

    assert first != second
    assert first.startswith("/g/")
    response = client.get(first.removesuffix("/display"))
    assert response.status_code == 200
    assert "Join as Player" in response.text
    assert "Host This Game" in response.text


def test_health_check_does_not_create_rooms():
    rooms = set(app.ROOMS)
    with TestClient(app.app) as client:
        assert client.get("/health").json() == {"status": "ok"}
    assert set(app.ROOMS) == rooms


def test_root_redirects_to_display():
    client = authenticated_client()

    response = client.get("/", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/display"


def test_public_base_url_is_used_for_join_urls(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://jeopardy.example.com/")

    assert app.get_join_url("ABC123") == "https://jeopardy.example.com/g/ABC123"


def test_only_one_host_can_claim_a_game():
    first_client = authenticated_client()
    game_code = create_authenticated_room(first_client)
    second_client = authenticated_client()

    response = second_client.post(
        f"/g/{game_code}/host/login",
        data={"pin": app.HOST_PIN},
        follow_redirects=False,
    )

    assert response.status_code == 409


def test_slow_display_does_not_delay_player_broadcast():
    async def run():
        room = app.create_room()
        display, phone = AsyncMock(), AsyncMock()
        team = room.state.add_or_update_player(None, "Red")
        await room.manager.add("display", display)
        await room.manager.add("player", phone, team.id)
        delivered = asyncio.Event()

        async def slow_send(payload):
            await delivered.wait()

        async def receive(payload):
            delivered.set()

        display.send_json.side_effect = slow_send
        phone.send_json.side_effect = receive
        await asyncio.wait_for(room.manager.broadcast(), timeout=2)
        assert delivered.is_set()
        app.ROOMS.pop(room.code)

    asyncio.run(run())


@pytest.mark.parametrize("selection, expected", [
    ("1", "1:fj-2019-07-26"),
    ("5167", "5167:fj-1997-01-13"),
    ("114", None),
    ("random", None),
])
def test_default_game_finals(selection, expected):
    bank = app.DEFAULT_BANK
    selected = bank.select(selection)
    final, = [c for c in selected.values() if c.round == app.FINAL_ROUND]
    if selection == "114":
        assert final.game_id is None
        assert all(final is not c for c in bank.fallback_finals)
    else:
        source = bank.mapped_finals[final.game_id]
        assert final is not source and final.id == source.id
        if expected:
            assert final.id == expected
