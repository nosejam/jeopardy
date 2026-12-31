import pytest

import game_state
from game_state import ClueBank, GameState, load_clues_from_text


TEST_CSV = """round,category,value,clue,answer,accepted_answers,daily_double
Jeopardy,U.S. Geography,200,This state is home to the Grand Canyon.,Arizona,,false
Jeopardy,U.S. Geography,400,This river forms much of the border between Texas and Mexico.,Rio Grande,,false
Jeopardy,U.S. Geography,600,This state capital has three words.,Salt Lake City,,false
Jeopardy,U.S. Geography,800,Mount Denali is in this state.,Alaska,,false
Jeopardy,U.S. Geography,1000,This state includes the Everglades.,Florida,,false
Jeopardy,Science,200,This planet is known as the Red Planet.,Mars,,true
Jeopardy,Science,400,This gas do plants take in.,Carbon dioxide,,false
Jeopardy,Science,600,This force pulls objects toward Earth.,Gravity,,false
Jeopardy,Science,800,This organ pumps blood.,Heart,,false
Jeopardy,Science,1000,This particle has a negative charge.,Electron,,false
Double Jeopardy,History,400,This document begins We the People.,Constitution,,false
Double Jeopardy,History,800,This war ended in 1865.,Civil War,,false
Double Jeopardy,History,1200,This purchase doubled U.S. territory.,Louisiana Purchase,,false
Double Jeopardy,History,1600,This wall fell in 1989.,Berlin Wall,,false
Double Jeopardy,History,2000,This empire was ruled by Caesar.,Roman Empire,,false
Final Jeopardy,State Capitals,0,This is the capital of Arizona.,Phoenix,,false
"""


def make_state() -> GameState:
    return GameState(
        title="Test",
        clues=load_clues_from_text(TEST_CSV),
        incorrect_subtracts_points=True,
        reopen_after_incorrect=True,
    )


def first_regular_clue(state: GameState):
    return next(c for c in state.clues.values() if c.round == "Jeopardy" and not c.daily_double)


def first_daily_double(state: GameState):
    return next(c for c in state.clues.values() if c.daily_double)


def test_csv_parsing_loads_rounds_and_daily_double():
    clues = load_clues_from_text(TEST_CSV)
    assert len(clues) >= 16
    assert any(c.round == "Jeopardy" for c in clues.values())
    assert any(c.round == "Double Jeopardy" for c in clues.values())
    assert any(c.round == "Final Jeopardy" for c in clues.values())
    assert any(c.daily_double for c in clues.values())


def test_load_clues_from_text_parses_uploaded_csv_in_memory():
    clues = load_clues_from_text(
        "round,category,value,clue,answer,accepted_answers,daily_double\n"
        "Jeopardy,Family,200,This person hosts dinner,Who is Pat?,Pat,false\n"
        "Final Jeopardy,Milestones,0,This was the big year,What is 1999?,,false\n"
    )

    assert len(clues) == 2
    assert any(c.clue == "This person hosts dinner" for c in clues.values())
    assert any(c.round == "Final Jeopardy" for c in clues.values())


def test_load_clues_from_text_parses_clue_bank_format():
    clues = load_clues_from_text(
        "category,clue,correct_response,value,round,daily_double,game_id,clue_id\n"
        "Family,This person hosts dinner,Pat,200,J!,false,42,abc\n"
    )

    clue = next(iter(clues.values()))
    assert clue.round == "Jeopardy"
    assert clue.answer == "Pat"
    assert clue.game_id == "42"


def test_load_clues_from_text_parses_fj_clue_bank_rows():
    clues = load_clues_from_text(
        "category,clue,correct_response,value,round,daily_double,game_id,clue_id\n"
        "FAMILY HISTORY,Year of the land run when the McGee family claimed land,1893,,FJ!,false,1,155\n"
    )

    clue = next(iter(clues.values()))
    assert clue.round == "Final Jeopardy"
    assert clue.category == "FAMILY HISTORY"
    assert clue.value == 0
    assert clue.answer == "1893"
    assert clue.game_id == "1"


def test_load_clues_from_text_parses_tab_delimited_fj_rows():
    clues = load_clues_from_text(
        "category\tclue\tcorrect_response\tvalue\tround\tdaily_double\tgame_id\tclue_id\n"
        "FAMILY HISTORY\tYear of the land run when the Port family claimed land\t1889\t\tFJ!\tfalse\t\t154\n"
    )

    clue = next(iter(clues.values()))
    assert clue.round == "Final Jeopardy"
    assert clue.value == 0
    assert clue.answer == "1889"


def test_load_game_replaces_clues_and_resets_current_game_only():
    state = make_state()
    player = state.add_or_update_player("p1", "Sarah")
    player.score = 1200
    old_clue = first_regular_clue(state)
    state.select_clue(old_clue.id)
    state.open_buzzers()

    new_clues = load_clues_from_text(
        "round,category,value,clue,answer,accepted_answers,daily_double\n"
        "Jeopardy,New,100,New clue,New response,,false\n"
    )
    state.load_game(new_clues)

    assert state.clues == new_clues
    assert old_clue.id not in state.clues
    assert state.players[player.id].score == 0
    assert state.status == "lobby"
    assert state.current_clue is None
    assert state.buzzer_open is False


def test_indexed_games_seek_logical_records_and_preserve_generated_ids(tmp_path, monkeypatch):
    csv_text = (
        "round,category,value,clue,answer,game_id\r\n"
        'J!,Test,200,"First line,\r\nsecond line",One,10\r\n'
        "J!,Other,400,Another clue,Two,2\r\n"
        "FJ!,Final,0,Last clue,Three,10\r\n"
    )
    path = tmp_path / "bank.csv"
    path.write_bytes(csv_text.encode("utf-8-sig"))
    bank = ClueBank.from_csv(path)
    assert bank.options == ["2", "10"]
    assert bank.count == 3 and not bank.memory
    expected = {key: c for key, c in game_state.load_clues(path).items() if c.game_id == "10"}
    parsed = []
    parse = game_state._parse_clue

    def record_parse(index, row):
        parsed.append(index)
        return parse(index, row)

    monkeypatch.setattr(game_state, "_parse_clue", record_parse)
    assert bank.select("10") == expected
    assert parsed == [1, 3]


def test_shared_bank_keeps_boards_and_uploads_private(tmp_path):
    rows = ["category,clue,correct_response,value,round,game_id,clue_id"]
    for game_id in ("1", "2"):
        for category in range(6):
            for value in (200, 400, 600, 800, 1000):
                rows.append(f"Cat {category},Prompt,Response,{value},J!,{game_id},{category}-{value}")
        rows.append(f"Last,Final prompt,Final response,0,FJ!,{game_id},final")
    path = tmp_path / "bank.csv"
    path.write_text("\n".join(rows))
    bank = ClueBank.from_csv(path)
    first = GameState(title="One", bank=bank)
    second = GameState(title="Two", bank=bank)
    assert first.bank is second.bank
    assert len(first.clues) == 31
    assert first.host_state("", "")["source_clue_count"] == 62
    for room in (first, second):
        room.set_game_selection("2")
        room.start_game()
        assert len(room.clues) == 31
    first.clues["2:0-200"].used = True
    assert not second.clues["2:0-200"].used
    first.load_source(load_clues_from_text(TEST_CSV))
    assert first.bank.path is None and first.game_options == []
    assert second.bank is bank and second.game_options == ["1", "2"]
    second.set_game_selection("1")
    assert all(c.game_id == "1" for c in second.clues.values())


def test_game_selection_loads_specific_game_id():
    clues = load_clues_from_text(
        "category,clue,correct_response,value,round,daily_double,game_id,clue_id\n"
        "Game One,One,One,200,J!,false,1,1\n"
        "Game Two,Two,Two,200,J!,false,2,1\n"
    )
    state = GameState(title="Test", clues=clues)

    state.set_game_selection("2")

    assert state.game_options == ["1", "2"]
    assert list(state.board()) == ["Game Two"]


def test_random_game_selects_six_complete_categories():
    rows = ["category,clue,correct_response,value,round,daily_double,game_id,clue_id"]
    for category_index in range(7):
        for value in (200, 400, 600, 800, 1000):
            rows.append(f"Cat {category_index},Clue {category_index}-{value},Response,{value},J!,false,,{category_index}-{value}")
    rows.append("Too Small,Only clue,Response,200,J!,false,,small")
    state = GameState(title="Test", clues=load_clues_from_text("\n".join(rows)))

    board = state.board("Jeopardy")

    assert len(board) == 6
    assert "Too Small" not in board
    assert all([200, 400, 600, 800, 1000] == [clue["value"] for clue in clues] for clues in board.values())


def test_first_buzz_locks_buzzer():
    state = make_state()
    state.set_timings({**state.timings, "tie_ms": 0})
    p1 = state.add_or_update_player("p1", "Sarah")
    p2 = state.add_or_update_player("p2", "Tom")
    state.select_clue(first_regular_clue(state).id)
    state.open_buzzers()

    assert state.buzz(p1.id) is True
    assert state.buzz(p2.id) is False
    assert state.first_buzzer == p1.id
    assert state.buzzer_open is False


def test_clue_timeout_and_board_control(monkeypatch):
    now = 100
    monkeypatch.setattr(game_state, "monotonic", lambda: now)
    state = make_state()
    state.set_timings({**state.timings, "tie_ms": 0})
    first = state.add_or_update_player("first", "First Team")
    second = state.add_or_update_player("second", "Second Team")
    state.start_game()
    assert state.public_state(first.id)["can_pick_clue"]
    assert not state.public_state(second.id)["can_pick_clue"]
    regular = [clue for clue in state.clues.values() if clue.round == "Jeopardy" and not clue.daily_double]
    state.pick_clue(regular[0].id, state.board_number)
    assert state.timer_deadline == 105
    now = 105
    assert state.expire_timer() and state.buzzer_open
    assert state.timer_deadline == 120
    now = 120
    assert not state.buzz(first.id)
    assert state.status == "clue_complete"
    assert state.answer_revealed and regular[0].used
    assert first.score == second.score == 0

    assert state.sound_event == 1 and state.sound_cue == "timeout"
    now = 125
    assert state.expire_timer() and state.status == "board"
    state.pick_clue(regular[1].id, state.board_number)
    state.open_buzzers()
    assert state.buzz(first.id)
    assert state.timer_deadline == 130
    now = 130
    assert state.expire_timer() and state.response_expired
    assert state.sound_event == 2 and state.sound_cue == "timeout"
    state.mark_incorrect()
    assert state.sound_event == 2
    assert first.score == -regular[1].value
    assert not state.buzzer_open and state.timer_phase == "open"
    now = 130.35
    assert state.expire_timer() and state.buzzer_open and state.timer_deadline == 145.35
    assert not state.buzz(first.id)
    assert state.buzz(second.id)
    state.mark_correct()
    assert state.answer_revealed and state.timer_deadline == 135.35
    assert state.sound_event == 3 and state.sound_cue == "correct"
    now = 135.35
    assert state.expire_timer()
    assert state.public_state(second.id)["can_pick_clue"]
    with pytest.raises(ValueError):
        state.pick_clue(regular[2].id, state.board_number, first.id)
    state.pick_clue(regular[2].id, state.board_number, second.id)
    with pytest.raises(ValueError):
        state.pick_clue(regular[3].id, state.board_number)
    assert state.current_clue is regular[2]


@pytest.mark.parametrize(("ballots", "award"), [
    ((True, False), 1), ((False, False), -1), ((False, None), -1), ((None, None), 1),
])
def test_auto_host_team_vote(monkeypatch, ballots, award):
    now = 100
    monkeypatch.setattr(game_state, "monotonic", lambda: now)
    state = make_state()
    state.set_timings({**state.timings, "tie_ms": 0})
    state.auto_host = True
    for pid in ("a", "b", "c"):
        state.add_or_update_player(pid, pid)
        state.connect_player(pid)
    state.connect_player("b")
    state.start_game()
    clue = first_regular_clue(state)
    state.pick_clue(clue.id, state.board_number, "a")
    state.open_buzzers()
    assert state.buzz("c") and state.timer_deadline == 105
    assert state.public_state("a")["revealed_answer"] is None
    now = 105
    assert state.expire_timer() and state.timer_phase == "vote"
    assert state.public_state("a")["revealed_answer"] == clue.answer
    for bad_id, number in (("c", state.response_number), ("a", state.response_number - 1)):
        with pytest.raises(ValueError):
            state.vote_response(bad_id, number, True)
    for pid, vote in zip(("b", "a"), ballots):
        if vote is not None:
            state.vote_response(pid, state.response_number, vote)
    if None not in ballots:
        assert state.timer_phase == "reveal"
        assert state.public_state("a")["revealed_answer"] == clue.answer
    with pytest.raises(ValueError):
        state.vote_response("b", state.response_number, True if ballots[0] is not None else None)
    assert not state.buzz("b")
    now = 110
    assert state.expire_timer() and state.status == "board"
    assert state.public_state("a")["revealed_answer"] is None
    assert clue.used and state.players["c"].score == award * clue.value
    assert state.sound_event == 1
    assert state.sound_cue == ("correct" if award == 1 else "incorrect")
    assert state.board_selector == ("c" if award == 1 else "a")


def test_multiple_devices_on_same_team_buzz_for_one_player():
    state = make_state()
    state.set_timings({**state.timings, "tie_ms": 0})
    team = state.add_or_update_player("team1", "Blue Team")
    state.connect_player(team.id)
    state.connect_player(team.id)
    state.select_clue(first_regular_clue(state).id)
    state.open_buzzers()

    assert state.buzz(team.id) is True
    assert state.first_buzzer == team.id
    assert state.players[team.id].socket_count == 2


def test_buzz_attempt_while_closed_is_ignored():
    state = make_state()
    player = state.add_or_update_player("p1", "Sarah")
    state.select_clue(first_regular_clue(state).id)

    assert state.buzz(player.id) is False
    assert state.first_buzzer is None


def test_incorrect_player_cannot_buzz_same_clue_after_reopen():
    state = make_state()
    state.set_timings({**state.timings, "tie_ms": 0})
    p1 = state.add_or_update_player("p1", "Sarah")
    p2 = state.add_or_update_player("p2", "Tom")
    state.select_clue(first_regular_clue(state).id)
    state.open_buzzers()
    state.buzz(p1.id)
    state.mark_incorrect()
    state.open_buzzers()

    assert state.buzz(p1.id) is False
    assert state.buzz(p2.id) is True


def test_incorrect_sound_without_score_deduction():
    state = make_state()
    state.set_timings({**state.timings, "tie_ms": 0})
    state.incorrect_subtracts_points = False
    player = state.add_or_update_player("p1", "Sarah")
    state.select_clue(first_regular_clue(state).id)
    state.open_buzzers()
    assert state.buzz(player.id)
    state.mark_incorrect()
    assert player.score == 0
    assert state.display_state("", "")["sound_cue"] == "incorrect"
    assert state.host_state("", "")["sound_event"] == 1
    state.set_score(player.id, 900)
    assert state.sound_event == 1


def test_incorrect_subtracts_points_and_correct_marks_clue_used():
    state = make_state()
    state.set_timings({**state.timings, "tie_ms": 0})
    clue = first_regular_clue(state)
    p1 = state.add_or_update_player("p1", "Sarah")
    p2 = state.add_or_update_player("p2", "Tom")
    state.select_clue(clue.id)
    state.open_buzzers()
    state.buzz(p1.id)
    state.mark_incorrect()
    assert state.players[p1.id].score == -clue.value

    state.open_buzzers()
    state.buzz(p2.id)
    state.mark_correct()
    assert state.players[p2.id].score == clue.value
    assert state.clues[clue.id].used is True


def test_correct_cannot_be_applied_twice_to_same_player():
    state = make_state()
    state.set_timings({**state.timings, "tie_ms": 0})
    clue = first_regular_clue(state)
    player = state.add_or_update_player("p1", "Sarah")
    state.select_clue(clue.id)
    state.open_buzzers()
    state.buzz(player.id)
    state.mark_correct()

    with pytest.raises(ValueError):
        state.mark_correct()
    assert state.players[player.id].score == clue.value


def test_incorrect_cannot_be_applied_twice_to_same_player():
    state = make_state()
    clue = first_daily_double(state)
    player = state.add_or_update_player("p1", "Sarah")
    state.select_clue(clue.id)
    state.set_daily_double(player.id, 500)
    state.mark_incorrect()

    with pytest.raises(ValueError):
        state.mark_incorrect()
    assert state.players[player.id].score == -500


def test_player_reconnection_uses_same_id_and_score():
    state = make_state()
    player = state.add_or_update_player("p1", "Sarah")
    state.players[player.id].score = 1200

    same = state.add_or_update_player("p1", "Sarah M")
    assert same.id == player.id
    assert same.score == 1200
    assert same.name == "Sarah M"


def test_daily_double_scoring_uses_wager():
    state = make_state()
    clue = first_daily_double(state)
    player = state.add_or_update_player("p1", "Sarah")
    state.select_clue(clue.id)
    state.set_daily_double(player.id, 1500)
    state.mark_correct()

    assert state.players[player.id].score == 1500
    assert state.clues[clue.id].used is True


def test_daily_double_incorrect_subtracts_wager():
    state = make_state()
    clue = first_daily_double(state)
    player = state.add_or_update_player("p1", "Sarah")
    state.select_clue(clue.id)
    state.set_daily_double(player.id, 700)
    state.mark_incorrect()

    assert state.players[player.id].score == -700
    assert state.clues[clue.id].used is True


def test_final_jeopardy_wager_calculations_and_locks():
    state = make_state()
    p1 = state.add_or_update_player("p1", "Sarah")
    p2 = state.add_or_update_player("p2", "Tom")
    state.players[p1.id].score = 3000
    state.players[p2.id].score = 2500
    state.start_final()
    state.submit_final_wager(p1.id, 1000)
    state.submit_final_wager(p2.id, 500)

    with pytest.raises(ValueError):
        state.submit_final_wager(p1.id, 1200)

    state.reveal_final_clue()
    state.submit_final_answer(p1.id, "Arizona")
    state.submit_final_answer(p2.id, "Nevada")
    assert state.display_state("", "")["final_thinking"]
    state.judge_final(p1.id, True)
    assert state.sound_cue == "correct"
    assert not state.display_state("", "")["final_thinking"]
    state.judge_final(p2.id, False)
    assert state.sound_cue == "incorrect"

    assert state.players[p1.id].score == 4000
    assert state.players[p2.id].score == 2000

    with pytest.raises(ValueError):
        state.judge_final(p1.id, True)
    assert state.players[p1.id].score == 4000


def test_final_jeopardy_starts_with_category_and_wagers_before_clue_reveal():
    state = make_state()
    player = state.add_or_update_player("p1", "Sarah")

    state.start_final()

    public = state.public_state(player.id)
    assert public["status"] == "final"
    assert public["final_phase"] == "wagers"
    assert not state.display_state("", "")["final_thinking"]
    assert public["final_category"]
    assert public["final_wager_submitted"] is False
    assert public["final_answer_submitted"] is False

    state.submit_final_wager(player.id, 500)
    public = state.public_state(player.id)
    assert public["final_wager_submitted"] is True
    assert public["final_phase"] == "wagers"

    state.reveal_final_clue()
    state.submit_final_answer(player.id, "A response")

    public = state.public_state(player.id)
    assert public["final_phase"] == "answers"
    assert public["final_answer_submitted"] is True


def test_final_jeopardy_team_submission_locks_wager_and_response():
    state = make_state()
    team = state.add_or_update_player("team1", "Blue Team")
    state.start_final()

    state.submit_final_wager(team.id, 600)
    with pytest.raises(ValueError):
        state.submit_final_wager(team.id, 800)

    state.reveal_final_clue()
    state.submit_final_answer(team.id, "First response")
    with pytest.raises(ValueError):
        state.submit_final_answer(team.id, "Second response")


def test_final_reveals_only_show_selected_wagers_and_responses_to_display():
    state = make_state()
    player = state.add_or_update_player("p1", "Sarah")
    state.start_final()
    state.submit_final_wager(player.id, 700)
    state.reveal_final_clue()
    state.submit_final_answer(player.id, "A response")

    display = state.display_state("http://127.0.0.1:8000", "/qr")
    assert display["final_reveals"] == []

    state.reveal_final_wager(player.id)
    display = state.display_state("http://127.0.0.1:8000", "/qr")
    assert display["final_reveals"][0]["player"]["name"] == "Sarah"
    assert display["final_reveals"][0]["wager"] == 700
    assert display["final_reveals"][0]["answer"] is None

    state.reveal_final_answer(player.id)
    display = state.display_state("http://127.0.0.1:8000", "/qr")
    assert display["final_reveals"][0]["answer"] == "A response"


def test_player_public_state_does_not_include_answers():
    state = make_state()
    player = state.add_or_update_player("p1", "Sarah")
    clue = first_regular_clue(state)
    state.select_clue(clue.id)

    public = state.public_state(player.id)
    assert "answer" not in public["current_clue"]
    assert "accepted_answers" not in public["current_clue"]
    host = state.host_state("http://127.0.0.1:8000", "/qr")
    assert host["current_clue"]["answer"] == clue.answer


def test_display_answer_reveals_to_players_as_well_as_display_and_host():
    state = make_state()
    player = state.add_or_update_player("p1", "Sarah")
    clue = first_regular_clue(state)
    state.select_clue(clue.id)
    assert state.public_state(player.id)["revealed_answer"] is None
    state.display_answer()

    public = state.public_state(player.id)
    display = state.display_state("http://127.0.0.1:8000", "/qr")
    host = state.host_state("http://127.0.0.1:8000", "/qr")

    assert public["revealed_answer"] == clue.answer
    assert display["revealed_answer"] == clue.answer
    assert host["revealed_answer"] == clue.answer


def test_scheduled_open_and_team_draw(monkeypatch):
    now = 100
    monkeypatch.setattr(game_state, "monotonic", lambda: now)
    state = make_state()
    for pid in ("a", "b", "c"):
        state.add_or_update_player(pid, pid)
    state.select_clue(first_regular_clue(state).id)
    assert state.public_state("a")["opens_at_ms"] == 105000
    state.open_buzzers(schedule=True)
    assert state.public_state("b")["opens_at_ms"] == 100350
    assert not state.buzz("a")
    now = 100.35
    assert state.buzz("a")
    assert state.next_deadline == pytest.approx(100.5)
    assert not state.buzz("a")
    now = 100.499
    assert state.buzz("b")
    assert state.first_buzzer is None
    assert state.buzz_candidates == {"a", "b"}
    monkeypatch.setattr(game_state.random, "choice", lambda candidates: sorted(candidates)[-1])
    now = 100.5
    assert not state.buzz("c")
    assert state.first_buzzer == "b"
    assert state.next_deadline == 105.5
    assert not state.buzz_candidates
    previous = state.buzz_round
    state.mark_incorrect()
    assert state.buzz_round != previous
    now = state.next_deadline
    assert not state.buzz("b")
    assert state.buzz("a")
    state.close_buzzers()
    now += 1
    assert not state.expire_timer() and state.first_buzzer is None
    assert not state.buzz_candidates


def test_custom_draw_crossing_buzz_timeout(monkeypatch):
    now = 100
    monkeypatch.setattr(game_state, "monotonic", lambda: now)
    state = make_state()
    state.auto_host = True
    state.add_or_update_player("a", "A")
    for invalid in (-1, 1001, False, 1.5):
        with pytest.raises(ValueError):
            state.set_timings({**state.timings, "tie_ms": invalid})
    state.set_timings({**state.timings, "tie_ms": 250})
    state.select_clue(first_regular_clue(state).id)
    state.open_buzzers()
    now = 114.99
    assert state.buzz("a")
    now = 115
    assert not state.expire_timer()
    now = 115.24
    assert state.expire_timer()
    assert state.first_buzzer == "a" and state.timer_phase == "auto_respond"


def test_episode_final_precedes_fallback(tmp_path):
    header = "round,category,value,clue,answer,game_id,clue_id\n"
    path = tmp_path / "bank.csv"
    path.write_text(header + "J!,Test,200,First,A,1,1\nFJ!,Test,,Final,B,1,2\nJ!,Test,200,Second,C,2,3\n")
    extra = tmp_path / "extra.csv"
    extra.write_text(header + "FJ!,Extra,,Fallback,D,,extra\n")
    bank = ClueBank.from_csv(path, fallback_path=extra)
    assert set(bank.select("1")) == {"1:1", "1:2"}
    assert set(bank.select("2")) == {"2:3", "extra"}
    assert set(ClueBank.from_memory(load_clues_from_text(path.read_text())).select("2")) == {"2:3"}
