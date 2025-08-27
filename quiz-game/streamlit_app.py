
from dataclasses import dataclass, asdict
from typing import List, Dict, Optional
import streamlit as st
from streamlit_autorefresh import st_autorefresh
import requests
import html
import random
import time
import json
import os
import uuid

# ---------------------------
# Config / Helpers
# ---------------------------
st.set_page_config(page_title="AI Powered Quiz Game", layout="wide")

DEFAULT_HISTORY_FILE = "quiz_history.jsonl"

def now_iso():
    return time.strftime("%Y-%m-%d %H:%M:%S")

def short(text, n=12):
    return text if len(text) <= n else text[:n] + "…"

# ---------------------------
# Models
# ---------------------------
@dataclass
class Question:
    question_text: str
    correct_answer: str
    options: List[str]

    @staticmethod
    def from_api(item: Dict) -> "Question":
        q = html.unescape(item.get("question", ""))
        correct = html.unescape(item.get("correct_answer", ""))
        incorrect = [html.unescape(x) for x in item.get("incorrect_answers", [])]
        options = incorrect + [correct]
        random.shuffle(options)
        return Question(question_text=q, correct_answer=correct, options=options)

@dataclass
class Player:
    name: str
    score: int = 0
    answers: List[Dict] = None

    def __post_init__(self):
        if self.answers is None:
            self.answers = []

    def record(self, q_index: int, question_text: str, chosen: Optional[str], correct: bool, time_taken: Optional[float], options: List[str]):
        self.answers.append({
            "question_index": q_index,
            "question": question_text,
            "chosen": chosen,
            "correct": bool(correct),
            "time_taken": None if time_taken is None else round(time_taken, 3),
            "correct_answer": next((o for o in options if o == options[options.index(o)]), None),
            "options": options
        })
        if correct:
            self.score += 1

# ---------------------------
# QuizSession (core logic)
# ---------------------------
class QuizSession:
    def __init__(self):
        self.id = str(uuid.uuid4())
        self.mode = "single"           # "single" or "versus"
        self.players: List[Player] = []
        self.questions: List[Question] = []
        self.current_index = 0
        self.num_questions = 5
        self.time_limit = 20
        self.started_at_question_ts = 0.0
        self.finished = False
        self.category_id = 9          # default general knowledge
        self.difficulty: Optional[str] = None

    # start a new quiz and fetch questions
    def start(self, mode: str, player_names: List[str], category_id: int, num_questions:int = 5, time_limit:int =20, difficulty: Optional[str]=None):
        self.mode = mode
        self.players = [Player(n) for n in player_names]
        self.num_questions = num_questions
        self.time_limit = time_limit
        self.current_index = 0
        self.finished = False
        self.category_id = category_id
        self.difficulty = difficulty
        self.fetch_questions()
        self.started_at_question_ts = time.time()
        # initialize answered flags in session_state for each player
        for p in self.players:
            st.session_state[f"answered_{p.name}"] = False

    def fetch_questions(self):
        # Request to OpenTriviaDB
        base = f"https://opentdb.com/api.php?amount={self.num_questions}&category={self.category_id}&type=multiple"
        if self.difficulty:
            base += f"&difficulty={self.difficulty}"
        try:
            r = requests.get(base, timeout=10)
            r.raise_for_status()
            data = r.json()
            results = data.get("results", [])
            self.questions = [Question.from_api(it) for it in results]
            if not self.questions:
                raise ValueError("No questions returned from API.")
        except Exception as e:
            st.error(f"Failed to fetch questions: {e}")
            self.questions = []

    def current_question(self) -> Optional[Question]:
        if 0 <= self.current_index < len(self.questions):
            return self.questions[self.current_index]
        return None

    def record_answer(self, player_name: str, chosen: Optional[str], time_taken: Optional[float]):
        q = self.current_question()
        if not q:
            return
        player = next((p for p in self.players if p.name == player_name), None)
        if not player:
            return
        correct = (chosen == q.correct_answer)
        player.record(self.current_index, q.question_text, chosen, correct, time_taken, q.options)
        st.session_state[f"answered_{player_name}"] = True

    def all_answered_or_timeup(self) -> bool:
        if self.mode == "single":
            return bool(st.session_state.get(f"answered_{self.players[0].name}", False)) or (time.time() - self.started_at_question_ts) >= self.time_limit
        else:
            flags = [bool(st.session_state.get(f"answered_{p.name}", False)) for p in self.players]
            return all(flags) or (time.time() - self.started_at_question_ts) >= self.time_limit

    def next_question(self):
        # reset answered flags
        for p in self.players:
            st.session_state[f"answered_{p.name}"] = False
        self.current_index += 1
        if self.current_index >= self.num_questions:
            self.finish()
        else:
            self.started_at_question_ts = time.time()

    def finish(self):
        self.finished = True

    def get_results(self) -> Dict:
        return {
            "id": self.id,
            "timestamp": now_iso(),
            "mode": self.mode,
            "players": [
                {"name": p.name, "score": p.score, "answers": p.answers} for p in self.players
            ],
            "num_questions": self.num_questions,
            "time_limit": self.time_limit,
            "category_id": self.category_id,
            "difficulty": self.difficulty
        }

# ---------------------------
# History store
# ---------------------------
class HistoryStore:
    def __init__(self, filename: str = DEFAULT_HISTORY_FILE):
        self.filename = filename
        if not os.path.exists(self.filename):
            with open(self.filename, "w", encoding="utf-8") as f:
                pass

    def append(self, record: Dict):
        with open(self.filename, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def read_all(self) -> List[Dict]:
        items = []
        if not os.path.exists(self.filename):
            return items
        with open(self.filename, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    items.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return items

# ---------------------------
# Small utilities / category map
# ---------------------------
CATEGORIES = {
    "General Knowledge": 9,
    "Computer Science": 18,
    "Science": 17,
    "History": 23,
    "Movies": 11
}

def format_seconds_left(total, elapsed):
    rem = max(0, int(total - elapsed))
    return rem

# ---------------------------
# App UI & flow
# ---------------------------
# session objects
if "quiz" not in st.session_state:
    st.session_state.quiz = QuizSession()
if "history" not in st.session_state:
    st.session_state.history = HistoryStore()

quiz: QuizSession = st.session_state.quiz
history: HistoryStore = st.session_state.history

st.title("🎯 AI Powered Quiz Game")
st.markdown("A polished interactive quiz demo (OpenTriviaDB).")

# Sidebar: setup / controls / history view
with st.sidebar:
    st.header("Setup")
    page = st.radio("Go to", ["Play", "History & Leaderboard", "About"], index=0)

    if page == "Play":
        mode_choice = st.selectbox("Mode", ["Single Player", "Friendly Match (2 players)"])
        num_q = st.slider("Number of questions", 3, 20, value=5)
        time_limit = st.slider("Time per question (seconds)", 5, 60, value=20)
        category = st.selectbox("Category", list(CATEGORIES.keys()), index=list(CATEGORIES.keys()).index("General Knowledge"))
        difficulty = st.selectbox("Difficulty (optional)", ["Any", "easy", "medium", "hard"])
        player_names = []
        if mode_choice.startswith("Single"):
            p1 = st.text_input("Player name", value="Player1")
            player_names = [p1.strip() or "Player1"]
        else:
            p1 = st.text_input("Player 1 name", value="Player1")
            p2 = st.text_input("Player 2 name", value="Player2")
            player_names = [p1.strip() or "Player1", p2.strip() or "Player2"]

        start_btn = st.button("Start Quiz")

        if start_btn:
            # initialize quiz session and start
            quiz = QuizSession()
            st.session_state.quiz = quiz
            diff_val = None if difficulty == "Any" else difficulty
            quiz.start(mode="single" if mode_choice.startswith("Single") else "versus",
                       player_names=player_names,
                       category_id=CATEGORIES[category],
                       num_questions=num_q,
                       time_limit=time_limit,
                       difficulty=diff_val)
            st.rerun()
  # safe to call; if your version doesn't have it, use st.rerun()

    elif page == "History & Leaderboard":
        st.header("Game History")
        items = history.read_all()
        if not items:
            st.info("No history yet. Play some games!")
        else:
            # show recent
            for rec in reversed(items[-10:]):
                ts = rec.get("timestamp")
                mode = rec.get("mode")
                scores = ", ".join([f"{p['name']}:{p['score']}" for p in rec.get("players", [])])

                st.write(f"- {ts} — {mode} — {scores}")

            # Leaderboard (aggregate top scorers by highest single-game score)
            leaderboard = {}
            for rec in items:
                for p in rec.get("players", []):
                    name = p.get("name")
                    score = int(p.get("score", 0))
                    if name not in leaderboard or score > leaderboard[name]:
                        leaderboard[name] = score
            if leaderboard:
                st.subheader("Leaderboard (best single-game score)")
                lb_rows = sorted([{"Player": k, "Best Score": v} for k, v in leaderboard.items()], key=lambda x: -x["Best Score"])
                st.table(lb_rows[:10])

    else:  # About
        st.markdown("**Streamlit AI Quiz Demo**")
        st.markdown("""
        - Uses OpenTriviaDB (multiple choice)
        - Single-player & friendly 2-player mode
        - Per-question timer with live countdown
        - History saved to JSONL
        """)
        st.markdown("Built for portfolio / interview demos. Expandable to web service or deploy on Streamlit Cloud.")

# Main page
if page != "Play":
    st.stop()

# If no quiz started show hint
if not quiz.questions or quiz.finished:
    if quiz.finished:
        st.success("🎉 Quiz finished — check the sidebar History to save or view results.")
    st.info("Configure the quiz in the sidebar and click **Start Quiz**.")
    st.stop()

# At this point, quiz is live and has questions
q_index = quiz.current_index
q_obj = quiz.current_question()
if not q_obj:
    st.error("No question loaded — please restart the quiz from the sidebar.")
    st.stop()

# Auto-refresh every 1s to update timer and allow non-blocking behavior.
# st_autorefresh returns how many times refreshed; we don't use it directly.
st_autorefresh(interval=1000, limit=None, key=f"autorefresh_{quiz.id}_{q_index}")

# compute elapsed and remaining
elapsed = time.time() - quiz.started_at_question_ts
remaining = format_seconds_left(quiz.time_limit, elapsed)

# layout: question / options / status
left, mid, right = st.columns([1.2, 1.0, 0.8])

with left:
    st.markdown(f"**Question {q_index + 1} / {quiz.num_questions}**")
    st.write(q_obj.question_text)
    st.write("")  # spacing
    st.progress(min(1.0, elapsed / quiz.time_limit) if quiz.time_limit else 0.0)
    st.markdown(f"### ⏳ Time left: **{remaining} s**")

with mid:
    st.subheader("Options")
    # Helper to render buttons for a player
    def option_button(player_name: str, option_text: str, opt_key: str):
        answered_flag = st.session_state.get(f"answered_{player_name}", False)
        disabled = answered_flag or (time.time() - quiz.started_at_question_ts) >= quiz.time_limit
        btn_key = f"btn_{player_name}_{q_index}_{opt_key}"
        clicked = st.button(option_text, key=btn_key, disabled=disabled)
        if clicked:
            time_taken = time.time() - quiz.started_at_question_ts
            quiz.record_answer(player_name, option_text, time_taken)
            # do not immediately advance; wait until both answered or time up; UI will update thanks to autorefresh

    # Single player
    if quiz.mode == "single":
        p = quiz.players[0]
        for i, opt in enumerate(q_obj.options):
            option_button(p.name, opt, i)
    else:
        # Versus: two columns for two players
        c1, c2 = st.columns(2)
        p1, p2 = quiz.players[0], quiz.players[1]
        with c1:
            st.markdown(f"**{p1.name}**")
            for i, opt in enumerate(q_obj.options):
                option_button(p1.name, opt, i)
        with c2:
            st.markdown(f"**{p2.name}**")
            for i, opt in enumerate(q_obj.options):
                option_button(p2.name, opt, i)

with right:
    st.subheader("Status")
    for p in quiz.players:
        answered = st.session_state.get(f"answered_{p.name}", False)
        icon = "✅" if answered else "❌"
        st.write(f"{icon} {p.name} — Score: {p.score}")

    st.write("")
    st.write("Correct answer revealed after all players answer or when time runs out.")
    if st.button("Forfeit / End Quiz"):
        quiz.finish()
        st.rerun()

# If all answered or time up -> reveal correct & allow Next
if quiz.all_answered_or_timeup():
    st.markdown("---")
    st.markdown(f"**Correct answer:** ✅ **{q_obj.correct_answer}**")

    # show each player's choice for this question (if any)
    for p in quiz.players:
        last = p.answers[-1] if p.answers else None
        if last and last["question_index"] == q_index:
            st.write(f"- {p.name}: Chosen = {last['chosen']} — Correct = {last['correct']} — Time = {last['time_taken']}s")
        else:
            st.write(f"- {p.name}: No answer (timed out)")

    # Next or Finish button
    if quiz.current_index + 1 < quiz.num_questions:
        if st.button("Next Question"):
            quiz.next_question()
            st.rerun()
    else:
        if st.button("Finish Quiz"):
            quiz.finish()
            # Save results automatically to history
            history.append(quiz.get_results())
            st.success("Results saved to history.")
            st.rerun()
