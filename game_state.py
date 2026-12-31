from __future__ import annotations

import csv
import io
import random
import secrets
import socket
from array import array
from dataclasses import dataclass, field, replace
from pathlib import Path
from time import monotonic
from typing import Any


NORMAL_ROUNDS = ("Jeopardy", "Double Jeopardy")
FINAL_ROUND = "Final Jeopardy"
DEFAULT_TIMINGS = {
    "open": 5, "buzz": 15, "respond": 5, "reveal": 5, "auto_respond": 5, "tie_ms": 150,
}
ROUND_ALIASES = {
    "J!": "Jeopardy",
    "JEOPARDY!": "Jeopardy",
    "JEOPARDY": "Jeopardy",
    "DJ!": "Double Jeopardy",
    "DOUBLE JEOPARDY!": "Double Jeopardy",
    "DOUBLE JEOPARDY": "Double Jeopardy",
    "FJ!": FINAL_ROUND,
    "FINAL JEOPARDY!": FINAL_ROUND,
    "FINAL JEOPARDY": FINAL_ROUND,
}
ROUND_VALUES = {
    "Jeopardy": (200, 400, 600, 800, 1000),
    "Double Jeopardy": (400, 800, 1200, 1600, 2000),
}


@dataclass
class Clue:
    id: str
    round: str
    category: str
    value: int
    clue: str
    answer: str
    accepted_answers: str
    daily_double: bool = False
    used: bool = False
    game_id: str | None = None

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "round": self.round,
            "category": self.category,
            "value": self.value,
            "clue": self.clue,
            "daily_double": self.daily_double,
            "used": self.used,
        }

    def host_dict(self) -> dict[str, Any]:
        data = self.public_dict()
        data.update({"answer": self.answer, "accepted_answers": self.accepted_answers})
        return data


@dataclass
class Player:
    id: str
    name: str
    score: int = 0
    connected: bool = False
    socket_count: int = 0

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "score": self.score,
            "connected": self.connected,
        }


@dataclass
class FinalEntry:
    wager: int | None = None
    answer: str | None = None
    locked_wager: bool = False
    locked_answer: bool = False
    revealed_wager: bool = False
    revealed_answer: bool = False
    judged: bool = False
    correct: bool | None = None


@dataclass
class GameState:
    title: str
    incorrect_subtracts_points: bool = True
    reopen_after_incorrect: bool = True
    maximum_players: int = 24
    sound_enabled: bool = True
    clues: dict[str, Clue] = field(default_factory=dict)
    bank: ClueBank | None = field(default=None, repr=False)
    current_game_selection: str = "random"
    players: dict[str, Player] = field(default_factory=dict)
    status: str = "lobby"
    current_round: str = "Jeopardy"
    current_clue_id: str | None = None
    buzzer_open: bool = False
    buzz_round: int = 0
    buzz_candidates: set[str] = field(default_factory=set)
    draw_deadline: float | None = None
    timer_deadline: float | None = None
    timer_phase: str | None = None
    timings: dict[str, int] = field(default_factory=lambda: DEFAULT_TIMINGS.copy())
    auto_host: bool = False
    eligible_voters: set[str] = field(default_factory=set)
    votes: dict[str, bool] = field(default_factory=dict)
    sound_event: int = 0
    sound_cue: str | None = None
    response_expired: bool = False
    response_number: int = 0
    board_number: int = 0
    board_selector: str | None = None
    first_buzzer: str | None = None
    current_respondent: str | None = None
    locked_out: set[str] = field(default_factory=set)
    judged_respondents: set[str] = field(default_factory=set)
    answer_revealed: bool = False
    daily_double_active: bool = False
    daily_double_player: str | None = None
    daily_double_wager: int | None = None
    final_phase: str = "idle"
    final_category: str | None = None
    final_clue_id: str | None = None
    final_entries: dict[str, FinalEntry] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.bank is None:
            self.bank = ClueBank.from_memory(self.clues)
        if self.bank.count:
            self.clues = self.bank.select(self.current_game_selection)

    @property
    def game_options(self) -> list[str]:
        return self.bank.options

    def load_source(self, clues: dict[str, Clue]) -> None:
        if not clues:
            raise ValueError("A clue source must include at least one clue.")
        bank = ClueBank.from_memory(clues)
        selection = self.current_game_selection
        if selection != "random" and selection not in bank.games:
            selection = "random"
        selected = bank.select(selection)
        self.bank = bank
        self.current_game_selection = selection
        self.load_game(selected)

    def load_game(self, clues: dict[str, Clue]) -> None:
        if not clues:
            raise ValueError("A game must include at least one clue.")
        self.clues = clone_clues(clues)
        self.reset()

    def set_game_selection(self, selection: str) -> None:
        selection = selection.strip() or "random"
        selected = self.bank.select(selection)
        self.current_game_selection = selection
        self.load_game(selected)

    def add_or_update_player(self, player_id: str | None, name: str) -> Player:
        clean_name = (name or "Player").strip()[:32] or "Player"
        if player_id and player_id in self.players:
            player = self.players[player_id]
            player.name = clean_name
            return player
        if len(self.players) >= self.maximum_players:
            raise ValueError("The game is full.")
        new_id = player_id or secrets.token_urlsafe(12)
        while new_id in self.players:
            new_id = secrets.token_urlsafe(12)
        player = Player(id=new_id, name=clean_name)
        if not self.players and self.status == "board":
            self.board_selector = new_id
        self.players[new_id] = player
        self.final_entries.setdefault(new_id, FinalEntry())
        return player

    def connect_player(self, player_id: str) -> None:
        if player_id in self.players:
            player = self.players[player_id]
            player.socket_count += 1
            player.connected = True

    def disconnect_player(self, player_id: str) -> None:
        if player_id in self.players:
            player = self.players[player_id]
            player.socket_count = max(0, player.socket_count - 1)
            player.connected = player.socket_count > 0

    def remove_player(self, player_id: str) -> None:
        self.buzz_candidates.discard(player_id)
        if not self.buzz_candidates:
            self.draw_deadline = None
        self.players.pop(player_id, None)
        self.final_entries.pop(player_id, None)
        self.locked_out.discard(player_id)
        if self.board_selector == player_id:
            self.board_selector = None
        if self.first_buzzer == player_id:
            self.first_buzzer = None
        if self.current_respondent == player_id:
            self.current_respondent = None
            self.close_buzzers()

    def board(self, round_name: str | None = None) -> dict[str, list[dict[str, Any]]]:
        target = round_name or self.current_round
        categories: dict[str, list[dict[str, Any]]] = {}
        for clue in self.clues.values():
            if clue.round != target or clue.round == FINAL_ROUND:
                continue
            categories.setdefault(clue.category, []).append(clue.public_dict())
        return {name: sorted(items, key=lambda c: c["value"]) for name, items in categories.items()}

    def start_game(self) -> None:
        self.clues = self.bank.select(self.current_game_selection)
        self.status = "board"
        self.current_round = "Jeopardy"
        self.current_clue_id = None
        self.close_buzzers()
        self.board_selector = next(iter(self.players), None)
        self.board_number += 1
        self.first_buzzer = None
        self.current_respondent = None
        self.locked_out.clear()
        self.judged_respondents.clear()
        self.answer_revealed = False
        self.daily_double_active = False
        self.daily_double_player = None
        self.daily_double_wager = None
        self.final_phase = "idle"
        self.final_category = None
        self.final_clue_id = None
        self.final_entries = {pid: FinalEntry() for pid in self.players}

    def set_round(self, round_name: str) -> None:
        if round_name not in NORMAL_ROUNDS:
            raise ValueError("Unsupported board round.")
        self.current_round = round_name
        self.return_to_board()

    def pick_clue(self, clue_id: str, board_number: int, player_id: str | None = None) -> None:
        if self.status != "board" or board_number != self.board_number:
            raise ValueError("This board is no longer accepting picks.")
        if player_id is not None and player_id != self.board_selector:
            raise ValueError("This team does not control the board.")
        if self.require_clue(clue_id).round != self.current_round:
            raise ValueError("That clue is not on this board.")
        self.select_clue(clue_id)

    def select_clue(self, clue_id: str) -> Clue:
        clue = self.require_clue(clue_id)
        if clue.used:
            raise ValueError("That clue is already used.")
        self.current_clue_id = clue_id
        self.status = "daily_double_intro" if clue.daily_double else "clue"
        self.close_buzzers()
        self.first_buzzer = None
        self.current_respondent = None
        self.locked_out.clear()
        self.judged_respondents.clear()
        self.answer_revealed = False
        self.daily_double_active = clue.daily_double
        self.daily_double_player = None
        self.daily_double_wager = clue.value if clue.daily_double else None
        if not clue.daily_double:
            self.start_timer("open")
        return clue

    def reveal_daily_double(self) -> None:
        if not self.current_clue or not self.current_clue.daily_double:
            raise ValueError("Current clue is not a Daily Double.")
        self.status = "clue"

    @property
    def current_clue(self) -> Clue | None:
        return self.clues.get(self.current_clue_id) if self.current_clue_id else None

    def require_clue(self, clue_id: str) -> Clue:
        if clue_id not in self.clues:
            raise ValueError("Unknown clue.")
        return self.clues[clue_id]

    def open_buzzers(self, *, schedule: bool = False) -> None:
        if not self.current_clue:
            raise ValueError("No clue is active.")
        if self.current_clue.used:
            raise ValueError("That clue is already complete.")
        if self.daily_double_active:
            raise ValueError("Daily Doubles are host-scored without open buzzers.")
        if self.status != "clue" or self.answer_revealed or self.current_respondent:
            raise ValueError("Buzzers cannot open for this clue right now.")
        if self.buzzer_open:
            return
        if schedule:
            # Give phones advance notice even for manual opens and rebounds.
            deadline = monotonic() + 0.35
            if self.timer_phase != "open" or self.timer_deadline > deadline:
                self.timer_phase = "open"
                self.timer_deadline = deadline
            return
        self.buzzer_open = True
        self.start_timer("buzz")
        self.first_buzzer = None
        self.current_respondent = None

    def close_buzzers(self) -> None:
        self.buzz_round += 1
        self.buzz_candidates.clear()
        self.draw_deadline = None
        self.buzzer_open = False
        self.timer_deadline = None
        self.timer_phase = None
        self.response_expired = False
        self.eligible_voters.clear()
        self.votes.clear()

    def set_timings(self, timings: Any) -> None:
        if not isinstance(timings, dict) or timings.keys() != DEFAULT_TIMINGS.keys():
            raise ValueError("Provide every timing setting.")
        window = timings["tie_ms"]
        if type(window) is not int or not 0 <= window <= 1000:
            raise ValueError("Tie window must be 0 to 1000 milliseconds.")
        if any(type(value) is not int or not 1 <= value <= 300 for key, value in timings.items() if key != "tie_ms"):
            raise ValueError("Timing settings must be whole seconds from 1 to 300.")
        self.timings = timings.copy()

    def start_timer(self, phase: str, duration: str | None = None) -> None:
        self.timer_phase = phase
        self.timer_deadline = monotonic() + self.timings[duration or phase]

    @property
    def next_deadline(self) -> float | None:
        # A timely first tap reserves the full window even at the end of a clue.
        return self.draw_deadline if self.draw_deadline is not None else self.timer_deadline

    def expire_timer(self) -> bool:
        if self.draw_deadline is not None:
            if monotonic() < self.draw_deadline:
                return False
            self.choose_respondent(random.choice(tuple(self.buzz_candidates)))
            return True
        if self.timer_deadline is None or monotonic() < self.timer_deadline:
            return False
        phase = self.timer_phase
        self.timer_deadline = self.timer_phase = None
        if phase == "open":
            self.open_buzzers()
        elif phase == "buzz":
            self.cue_sound("timeout")
            self.finish_clue()
        elif phase == "respond":
            self.response_expired = True
            self.cue_sound("timeout")
        elif phase == "auto_respond":
            self.begin_voting()
        elif phase == "vote":
            self.finish_voting()
            self.return_to_board()
        elif phase == "reveal":
            self.return_to_board()
        return True

    def buzz(self, player_id: str) -> bool:
        self.expire_timer()
        if not self.buzzer_open or self.first_buzzer or player_id in self.locked_out:
            return False
        if player_id in self.judged_respondents:
            return False
        if player_id not in self.players:
            return False
        if self.draw_deadline is not None or self.timings["tie_ms"]:
            if player_id in self.buzz_candidates:
                return False
            if self.draw_deadline is None:
                self.draw_deadline = monotonic() + self.timings["tie_ms"] / 1000
            self.buzz_candidates.add(player_id)
        else:
            self.choose_respondent(player_id)
        return True

    def choose_respondent(self, player_id: str) -> None:
        self.draw_deadline = None
        self.buzz_candidates.clear()
        self.first_buzzer = player_id
        self.current_respondent = player_id
        self.buzzer_open = False
        self.start_timer("auto_respond" if self.auto_host else "respond")
        self.response_number += 1

    def cue_sound(self, cue: str) -> None:
        if self.sound_enabled:
            self.sound_event += 1
            self.sound_cue = cue

    def mark_correct(self, wager: int | None = None) -> None:
        player_id = self.daily_double_player if self.daily_double_active else self.current_respondent
        if not player_id:
            raise ValueError("No respondent selected.")
        clue = self.current_clue
        if not clue:
            raise ValueError("No clue is active.")
        self._ensure_not_judged(player_id)
        amount = self._score_amount(wager)
        self.players[player_id].score += amount
        self.cue_sound("correct")
        self.judged_respondents.add(player_id)
        self.board_selector = player_id
        self.finish_clue()

    def mark_incorrect(self, wager: int | None = None) -> None:
        player_id = self.daily_double_player if self.daily_double_active else self.current_respondent
        if not player_id:
            raise ValueError("No respondent selected.")
        self._ensure_not_judged(player_id)
        amount = self._score_amount(wager)
        if self.incorrect_subtracts_points:
            self.players[player_id].score -= amount
        if not self.response_expired:
            self.cue_sound("incorrect")
        self.judged_respondents.add(player_id)
        self.locked_out.add(player_id)
        self.close_buzzers()
        self.first_buzzer = None
        self.current_respondent = None
        if self.daily_double_active or not self.reopen_after_incorrect:
            self.finish_clue()
        else:
            self.open_buzzers(schedule=True)

    def begin_voting(self) -> None:
        self.answer_revealed = True
        self.eligible_voters = {
            pid for pid, player in self.players.items()
            if player.connected and pid != self.current_respondent
        }
        self.start_timer("vote", "reveal")
        if not self.eligible_voters:
            self.finish_voting()

    def vote_response(self, player_id: str, response_number: int, correct: bool) -> None:
        self.expire_timer()
        if (self.timer_phase != "vote" or response_number != self.response_number
                or player_id not in self.eligible_voters or player_id in self.votes
                or type(correct) is not bool):
            raise ValueError("This team cannot vote on this response.")
        self.votes[player_id] = correct
        if self.votes.keys() == self.eligible_voters:
            self.finish_voting()

    def finish_voting(self) -> None:
        deadline = self.timer_deadline
        player = self.players.get(self.current_respondent)
        if player:
            correct = 2 * sum(self.votes.values()) >= len(self.votes)
            self.cue_sound("correct" if correct else "incorrect")
            if correct:
                player.score += self._score_amount()
                self.board_selector = player.id
            elif self.incorrect_subtracts_points:
                player.score -= self._score_amount()
        self.close_clue()
        self.timer_phase = "reveal"
        self.timer_deadline = deadline

    def finish_clue(self) -> None:
        self.answer_revealed = True
        self.close_clue()
        self.start_timer("reveal")

    def display_answer(self) -> None:
        if not self.current_clue:
            raise ValueError("No clue is active.")
        self.answer_revealed = True
        self.close_buzzers()

    def close_clue(self, mark_used: bool = True) -> None:
        if self.current_clue and mark_used:
            self.current_clue.used = True
        self.close_buzzers()
        self.current_respondent = None
        self.status = "clue_complete"

    def return_to_board(self) -> None:
        self.current_clue_id = None
        self.close_buzzers()
        self.board_number += 1
        self.first_buzzer = None
        self.current_respondent = None
        self.locked_out.clear()
        self.judged_respondents.clear()
        self.answer_revealed = False
        self.daily_double_active = False
        self.daily_double_player = None
        self.daily_double_wager = None
        self.status = "board"

    def adjust_score(self, player_id: str, delta: int) -> None:
        self.players[player_id].score += delta

    def set_score(self, player_id: str, score: int) -> None:
        self.players[player_id].score = score

    def set_daily_double(self, player_id: str | None, wager: int | None) -> None:
        self.daily_double_player = player_id
        self.daily_double_wager = wager

    def show_scoreboard(self, final: bool = False) -> None:
        self.status = "final_standings" if final else "scoreboard"
        self.close_buzzers()

    def reset(self) -> None:
        for player in self.players.values():
            player.score = 0
        for clue in self.clues.values():
            clue.used = False
        self.status = "lobby"
        self.current_round = "Jeopardy"
        self.current_clue_id = None
        self.close_buzzers()
        self.board_selector = None
        self.first_buzzer = None
        self.current_respondent = None
        self.locked_out.clear()
        self.judged_respondents.clear()
        self.answer_revealed = False
        self.daily_double_active = False
        self.daily_double_player = None
        self.daily_double_wager = None
        self.final_phase = "idle"
        self.final_entries = {pid: FinalEntry() for pid in self.players}

    def start_final(self) -> None:
        final_clues = [c for c in self.clues.values() if c.round == FINAL_ROUND]
        if not final_clues:
            raise ValueError("No Final Jeopardy clue found.")
        clue = final_clues[0]
        self.return_to_board()
        self.current_clue_id = clue.id
        self.final_clue_id = clue.id
        self.final_category = clue.category
        self.status = "final"
        self.final_phase = "wagers"
        self.final_entries = {pid: self.final_entries.get(pid, FinalEntry()) for pid in self.players}

    def submit_final_wager(self, player_id: str, wager: int) -> None:
        entry = self.final_entries.setdefault(player_id, FinalEntry())
        if entry.locked_wager:
            raise ValueError("Final Jeopardy wager is already submitted.")
        entry.wager = max(0, int(wager))
        entry.locked_wager = True

    def reveal_final_clue(self) -> None:
        self.final_phase = "answers"

    def submit_final_answer(self, player_id: str, answer: str) -> None:
        entry = self.final_entries.setdefault(player_id, FinalEntry())
        if entry.locked_answer:
            raise ValueError("Final Jeopardy answer is already submitted.")
        entry.answer = answer.strip()[:500]
        entry.locked_answer = True

    def reveal_final_wager(self, player_id: str) -> None:
        entry = self.final_entries.setdefault(player_id, FinalEntry())
        if not entry.locked_wager:
            raise ValueError("Final Jeopardy wager has not been submitted.")
        entry.revealed_wager = True

    def reveal_final_answer(self, player_id: str) -> None:
        entry = self.final_entries.setdefault(player_id, FinalEntry())
        if not entry.locked_answer:
            raise ValueError("Final Jeopardy response has not been submitted.")
        entry.revealed_answer = True

    def judge_final(self, player_id: str, correct: bool) -> None:
        entry = self.final_entries.setdefault(player_id, FinalEntry())
        if entry.judged:
            raise ValueError("That Final Jeopardy answer has already been judged.")
        wager = entry.wager or 0
        self.players[player_id].score += wager if correct else -wager
        entry.judged = True
        entry.correct = correct
        self.cue_sound("correct" if correct else "incorrect")

    def reset_final_player(self, player_id: str, field_name: str) -> None:
        entry = self.final_entries.setdefault(player_id, FinalEntry())
        if field_name == "wager":
            entry.wager = None
            entry.locked_wager = False
            entry.revealed_wager = False
        elif field_name == "answer":
            entry.answer = None
            entry.locked_answer = False
            entry.revealed_answer = False

    def _score_amount(self, wager: int | None = None) -> int:
        clue = self.current_clue
        if not clue:
            raise ValueError("No clue is active.")
        if self.daily_double_active:
            return int(wager if wager is not None else self.daily_double_wager or clue.value)
        return clue.value

    def _ensure_not_judged(self, player_id: str) -> None:
        if player_id in self.judged_respondents:
            raise ValueError("That player has already been marked for this clue.")

    def public_state(self, player_id: str | None = None) -> dict[str, Any]:
        clue = self.current_clue.public_dict() if self.current_clue and self.status not in {"board", "lobby"} else None
        my_final = self.final_entries.get(player_id, FinalEntry()) if player_id else FinalEntry()
        return {
            "title": self.title,
            "status": self.status,
            "current_round": self.current_round,
            "players": self.sorted_players(),
            "me": self.players[player_id].public_dict() if player_id in self.players else None,
            "board": self.board(),
            "current_clue": clue,
            "buzzer_open": self.buzzer_open,
            "buzz_round": self.buzz_round,
            "opens_at_ms": self.timer_deadline * 1000 if self.timer_phase == "open" else None,
            "timer_remaining": max(0, self.timer_deadline - monotonic()) if self.timer_deadline is not None else None,
            "timer_phase": self.timer_phase,
            "can_vote": self.timer_phase == "vote" and player_id in self.eligible_voters and player_id not in self.votes,
            "has_voted": player_id in self.votes,
            "revealed_answer": (
                self.current_clue.answer
                if clue and self.answer_revealed
                and not (self.status == "final" and self.final_phase == "wagers")
                else None
            ),
            "response_expired": self.response_expired,
            "response_number": self.response_number,
            "board_number": self.board_number,
            "can_pick_clue": self.status == "board" and player_id is not None and player_id == self.board_selector,
            "first_buzzer": self.first_buzzer,
            "first_buzzer_name": self.player_name(self.first_buzzer),
            "current_respondent": self.current_respondent,
            "locked_out": list(self.locked_out),
            "judged_respondents": list(self.judged_respondents),
            "eligible_to_buzz": bool(
                player_id
                and self.buzzer_open
                and player_id not in self.locked_out
                and player_id not in self.judged_respondents
                and not self.first_buzzer
            ),
            "daily_double_active": self.daily_double_active,
            "daily_double_player": self.daily_double_player,
            "final_phase": self.final_phase,
            "final_category": self.final_category,
            "final_wager_submitted": my_final.locked_wager,
            "final_answer_submitted": my_final.locked_answer,
        }

    def display_state(self, join_url: str, qr_url: str) -> dict[str, Any]:
        state = self.public_state()
        state.update({"join_url": join_url, "qr_url": qr_url})
        state["answer_revealed"] = self.answer_revealed
        state["sound_event"] = self.sound_event
        state["sound_cue"] = self.sound_cue
        state["sound_enabled"] = self.sound_enabled
        state["final_thinking"] = (
            self.status == "final" and self.final_phase == "answers"
            and not self.answer_revealed
            and not any(entry.revealed_answer or entry.judged for entry in self.final_entries.values())
        )
        state["final_reveals"] = [
            {
                "player": self.players[pid].public_dict(),
                "wager": entry.wager if entry.revealed_wager else None,
                "answer": entry.answer if entry.revealed_answer else None,
                "revealed_wager": entry.revealed_wager,
                "revealed_answer": entry.revealed_answer,
                "correct": entry.correct,
                "judged": entry.judged,
            }
            for pid, entry in self.final_entries.items()
            if pid in self.players and (entry.revealed_wager or entry.revealed_answer)
        ]
        return state

    def host_state(self, join_url: str, qr_url: str) -> dict[str, Any]:
        state = self.display_state(join_url, qr_url)
        state["current_clue"] = self.current_clue.host_dict() if self.current_clue else None
        state["answers_visible"] = True
        state["timings"] = self.timings.copy()
        state["auto_host"] = self.auto_host
        state["game_selection"] = self.current_game_selection
        state["game_options"] = self.game_options
        state["source_clue_count"] = self.bank.count
        state["final_entries"] = {
            pid: {
                "player": self.players[pid].public_dict(),
                "wager": entry.wager,
                "answer": entry.answer,
                "locked_wager": entry.locked_wager,
                "locked_answer": entry.locked_answer,
                "revealed_wager": entry.revealed_wager,
                "revealed_answer": entry.revealed_answer,
                "judged": entry.judged,
                "correct": entry.correct,
            }
            for pid, entry in self.final_entries.items()
            if pid in self.players
        }
        return state

    def sorted_players(self) -> list[dict[str, Any]]:
        return [p.public_dict() for p in sorted(self.players.values(), key=lambda p: (-p.score, p.name.lower()))]

    def player_name(self, player_id: str | None) -> str | None:
        return self.players[player_id].name if player_id in self.players else None


REQUIRED_CSV_COLUMNS = {"round", "category", "value", "clue"}


def load_clues(csv_path: str | Path) -> dict[str, Clue]:
    with Path(csv_path).open(newline="", encoding="utf-8-sig") as handle:
        sample = handle.read(8192)
        handle.seek(0)
        return _load_clues_from_reader(csv.DictReader(handle, dialect=sniff_csv_dialect(sample)))


def load_clues_from_text(csv_text: str) -> dict[str, Clue]:
    return _load_clues_from_reader(csv.DictReader(io.StringIO(csv_text), dialect=sniff_csv_dialect(csv_text[:8192])))


def _validate_header(reader: csv.DictReader) -> None:
    if not reader.fieldnames:
        raise ValueError("CSV file is empty.")
    missing = REQUIRED_CSV_COLUMNS - set(reader.fieldnames)
    if missing:
        raise ValueError(f"CSV is missing required column(s): {', '.join(sorted(missing))}.")
    if "answer" not in reader.fieldnames and "correct_response" not in reader.fieldnames:
        raise ValueError("CSV is missing required column: answer or correct_response.")


def _load_clues_from_reader(reader: csv.DictReader) -> dict[str, Clue]:
    _validate_header(reader)
    clues = {}
    for index, row in enumerate(reader, start=1):
        clue = _parse_clue(index, row)
        clues[clue.id] = clue
    if not clues:
        raise ValueError("CSV contains no clues.")
    return clues


def _parse_clue(index: int, row: dict[str, str]) -> Clue:
    round_name = normalize_round(row["round"])
    category = row["category"].strip()
    raw_value = (row.get("value") or "0").strip()
    try:
        value = int(raw_value) if raw_value else 0
    except ValueError as exc:
        raise ValueError(f"Row {index} has an invalid value: {raw_value}.") from exc
    clue_text = row["clue"].strip()
    answer = (row.get("answer") or row.get("correct_response") or "").strip()
    if not round_name or not category or not clue_text or not answer:
        raise ValueError(f"Row {index} is missing round, category, clue, or answer text.")
    source_clue_id = (row.get("clue_id") or "").strip()
    game_id = (row.get("game_id") or "").strip() or None
    clue_id = source_clue_id or f"{round_name}:{category}:{value}:{index}"
    if game_id:
        clue_id = f"{game_id}:{clue_id}"
    return Clue(
        id=clue_id,
        round=round_name,
        category=category,
        value=value,
        clue=clue_text,
        answer=answer,
        accepted_answers=(row.get("accepted_answers") or "").strip(),
        daily_double=(row.get("daily_double") or "").strip().lower() in {"true", "1", "yes", "y"},
        game_id=game_id,
    )


def normalize_round(raw_round: str) -> str:
    value = (raw_round or "").strip()
    return ROUND_ALIASES.get(value.upper(), value)


def sniff_csv_dialect(sample: str) -> csv.Dialect:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t;")
    except csv.Error:
        return csv.excel


def game_id_sort_key(game_id: str) -> tuple[int, int | str]:
    return (0, int(game_id)) if game_id.isdigit() else (1, game_id.lower())


class ClueBank:
    """Shared row lookup for a local CSV, or a private in-memory upload."""

    def __init__(self) -> None:
        self.path: Path | None = None
        self.memory: list[Clue] = []
        self.offsets = array("Q")
        self.games: dict[str, list[int]] = {}
        self.finals: list[int] = []
        self.fallback_finals: list[Clue] = []
        self.mapped_finals: dict[str, Clue] = {}
        self.categories: dict[str, dict[str, dict[int, list[int]]]] = {
            name: {} for name in ROUND_VALUES
        }
        self.options: list[str] = []
        self.count = 0

    @classmethod
    def from_csv(
        cls, path: Path, *, fallback_path: Path | None = None, mapped_path: Path | None = None
    ) -> ClueBank:
        bank = cls()
        bank.path = path
        if fallback_path is not None:
            bank.fallback_finals = list(load_clues(fallback_path).values())
            if any(c.round != FINAL_ROUND or c.game_id for c in bank.fallback_finals):
                raise ValueError("Fallback clues must be FJ! rows with blank game IDs.")
        with path.open(newline="", encoding="utf-8-sig") as handle:
            bank.dialect = sniff_csv_dialect(handle.read(8192))
            handle.seek(0)
            # readline preserves seek cookies. DictReader consumes a whole logical
            # record, including any quoted newlines, before we save the next one.
            reader = csv.DictReader(iter(handle.readline, ""), dialect=bank.dialect)
            _validate_header(reader)
            bank.columns = reader.fieldnames
            offset = handle.tell()
            for index, row in enumerate(reader, 1):
                bank.offsets.append(offset)
                bank._index(_parse_clue(index, row))
                offset = handle.tell()
        if mapped_path is not None:
            with mapped_path.open(newline="", encoding="utf-8-sig") as handle:
                for index, row in enumerate(csv.DictReader(handle), 1):
                    final = _parse_clue(index, row)
                    if final.round != FINAL_ROUND or final.game_id not in bank.games:
                        raise ValueError(f"Invalid mapped final at row {index}.")
                    if final.game_id in bank.mapped_finals:
                        raise ValueError(f"Duplicate final for game {final.game_id}.")
                    bank.mapped_finals[final.game_id] = final
        bank._finish()
        return bank

    @classmethod
    def from_memory(cls, clues: dict[str, Clue]) -> ClueBank:
        bank = cls()
        bank.memory = list(clues.values())
        for clue in bank.memory:
            bank._index(clue)
        bank._finish()
        return bank

    def _index(self, clue: Clue) -> None:
        row = self.count
        self.count += 1
        if clue.game_id:
            self.games.setdefault(clue.game_id, []).append(row)
        if clue.round == FINAL_ROUND:
            self.finals.append(row)
        elif clue.round in ROUND_VALUES and clue.value in ROUND_VALUES[clue.round]:
            values = self.categories[clue.round].setdefault(clue.category, {})
            values.setdefault(clue.value, []).append(row)

    def _finish(self) -> None:
        self.options = sorted(self.games, key=game_id_sort_key)
        for name, categories in self.categories.items():
            self.categories[name] = {
                category: values for category, values in categories.items()
                if len(values) == len(ROUND_VALUES[name])
            }

    def _random_rows(self) -> list[int]:
        rows = []
        for name, categories in self.categories.items():
            if len(categories) < 6:
                continue
            for category in random.sample(list(categories), 6):
                rows.extend(random.choice(categories[category][value]) for value in ROUND_VALUES[name])
        if not rows:
            # Small practice boards can be played as supplied.
            if self.count <= 61 or self.path is None:
                return list(range(self.count))
            if self.options:
                return self.games[random.choice(self.options)]
            raise ValueError("No complete round or game ID in the default bank.")
        if self.finals:
            rows.append(random.choice(self.finals))
        return rows

    def select(self, selection: str) -> dict[str, Clue]:
        rows = self._random_rows() if selection == "random" else self.games.get(selection)
        if not rows:
            raise ValueError("Unknown game ID.")
        if self.path is None:
            return {self.memory[i].id: replace(self.memory[i], used=False) for i in rows}

        # Each selection has its own cursor and mutable Clue objects.
        selected = {}
        with self.path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(iter(handle.readline, ""), fieldnames=self.columns, dialect=self.dialect)
            for i in rows:
                handle.seek(self.offsets[i])
                clue = _parse_clue(i + 1, next(reader))
                selected[clue.id] = clue
        if not any(c.round == FINAL_ROUND for c in selected.values()):
            final = self.mapped_finals.get(selection)
            if selection == "random" and self.mapped_finals:
                final = random.choice(list(self.mapped_finals.values()))
            if final is None and self.fallback_finals:
                final = random.choice(self.fallback_finals)
            if final is not None:
                selected[final.id] = replace(final, used=False)
        return selected


def clone_clues(clues: dict[str, Clue]) -> dict[str, Clue]:
    return {clue_id: replace(clue, used=False) for clue_id, clue in clues.items()}


def local_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()
