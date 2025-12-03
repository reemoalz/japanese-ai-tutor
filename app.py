import os
import json
import time
import csv
import random
from io import StringIO

import streamlit as st
import google.generativeai as genai

# ---------- Page & basic config ----------
st.set_page_config(page_title="日本語 AI Tutor", page_icon="🌸", layout="wide")

# Read secrets / env
API_KEY = st.secrets.get("GEMINI_API_KEY", os.getenv("GEMINI_API_KEY"))
MODEL_NAME = st.secrets.get("MODEL", os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
if not API_KEY:
    st.error("Missing GEMINI_API_KEY. Add it in .streamlit/secrets.toml or set env var.")
    st.stop()

genai.configure(api_key=API_KEY)

# ---------- Sidebar ----------
st.sidebar.title("⚙️ Settings")
MODEL_NAME = st.sidebar.text_input("Gemini model", value=MODEL_NAME, help="e.g., gemini-2.5-flash")
st.sidebar.slider("Creativity (temperature)", 0.0, 1.0, 0.4, 0.1, key="temp")
temperature = st.session_state.get("temp", 0.4)
st.sidebar.caption("Keep your API key in .streamlit/secrets.toml")

# ---------- LLM wrapper ----------
def call_llm(prompt: str, temperature: float = 0.4, max_tokens: int = 2048, retries: int = 2) -> str:
    """Call Gemini and return response text or a readable error."""
    for attempt in range(retries + 1):
        try:
            model = genai.GenerativeModel(MODEL_NAME)
            resp = model.generate_content(
                prompt,
                generation_config=genai.types.GenerationConfig(
                    temperature=temperature,
                    max_output_tokens=max_tokens
                )
            )
            text = (getattr(resp, "text", "") or "").strip()
            if not text and getattr(resp, "candidates", None):
                for c in resp.candidates:
                    parts = getattr(getattr(c, "content", None), "parts", []) or []
                    for p in parts:
                        if hasattr(p, "text") and p.text:
                            text += p.text
                text = text.strip()
            return text if text else "⚠️ Empty response from the model."
        except Exception as e:
            if attempt == retries:
                return f"⚠️ Error: {e}"
            time.sleep(0.6 + attempt * 0.6)

def parse_quiz_json(text: str):
    """Parse quiz JSON: { 'questions': [ {question, choices[4], answer, explanation} ] }"""
    text = (text or "").strip()
    if not text:
        raise ValueError("Empty model output.")
    if text.startswith("{") and text.endswith("}"):
        return json.loads(text)
    s, e = text.find("{"), text.rfind("}")
    if s != -1 and e != -1 and e > s:
        return json.loads(text[s:e+1])
    raise ValueError("Could not parse quiz JSON.")

# ---------- Session state ----------
if "vocab" not in st.session_state:
    st.session_state.vocab = []  # list of dicts: {"ja","kana","romaji","en","note"}

# Flashcards state (deck-only)
if "fc_order" not in st.session_state:
    st.session_state.fc_order = []
if "fc_index" not in st.session_state:
    st.session_state.fc_index = 0
if "fc_show_answer" not in st.session_state:
    st.session_state.fc_show_answer = False

# Deck-quiz state (deck-only)
if "dq_questions" not in st.session_state:
    st.session_state.dq_questions = []  # list of {"q","a","choices","mode"}
if "dq_index" not in st.session_state:
    st.session_state.dq_index = 0
if "dq_score" not in st.session_state:
    st.session_state.dq_score = 0
if "dq_done" not in st.session_state:
    st.session_state.dq_done = False

# JLPT state
if "quiz" not in st.session_state:
    st.session_state.quiz = {"questions": [], "index": 0, "score": 0, "done": False}

# Bulk add UI state
if "show_bulk_add" not in st.session_state:
    st.session_state.show_bulk_add = False

# ---------- Header ----------
st.title("🌸 Japanese AI Tutor")
st.caption("Translate • Learn • Practice • Quiz — JLPT-friendly (N5 → N1)")

# ===== Global bulk add to deck =====
head_l, head_r = st.columns([6, 2])
with head_r:
    if st.button("➕ Add List to Deck", help="Paste many words at once"):
        st.session_state.show_bulk_add = not st.session_state.show_bulk_add

if st.session_state.show_bulk_add:
    st.info(
        "Paste one item per line. Supported formats:\n"
        "- JA | EN\n"
        "- JA | KANA | ROMAJI | EN | NOTE\n"
        "- Or CSV-style: JA,EN  (or JA,KANA,ROMAJI,EN,NOTE)"
    )
    bulk_text = st.text_area(
        "Your list",
        height=220,
        placeholder="食べる | to eat\n会社 | company\n犬,いぬ,inu,dog,animal\n学校 | がっこう | gakkō | school | N5"
    )
    c1, c2 = st.columns([1,1])
    with c1:
        add_all = st.button("Add All ➕", type="primary")
    with c2:
        cancel_bulk = st.button("Cancel")

    if cancel_bulk:
        st.session_state.show_bulk_add = False

    def _split_line(line: str):
        parts = [p.strip() for p in (line.split("|") if "|" in line else line.split(","))]
        while len(parts) < 5:
            parts.append("")
        return parts[:5]  # JA, KANA, ROMAJI, EN, NOTE

    if add_all:
        if not bulk_text.strip():
            st.warning("Paste at least one line.")
        else:
            added = 0
            for raw in bulk_text.splitlines():
                line = raw.strip()
                if not line:
                    continue
                ja, kana, romaji, en, note = _split_line(line)
                if ja and en:  # minimal requirement
                    st.session_state.vocab.append({
                        "ja": ja, "kana": kana, "romaji": romaji, "en": en, "note": note
                    })
                    added += 1
            if added:
                st.success(f"Added {added} item(s) to your deck ✅")
                st.session_state.show_bulk_add = False
            else:
                st.error("Couldn’t find valid lines. Each line needs at least JA and EN.")

# ---------- Tabs ----------
tab1, tab2, tab3, tab4, tab5 = st.tabs(
    ["EN → JA", "JA → EN", "Example Sentences", "JLPT Quiz", "My Deck + Practice"]
)

# === TAB 1: EN -> JA ===
with tab1:
    st.subheader("English → Japanese (with kana, romaji, and grammar notes)")
    colA, colB = st.columns([2, 3], gap="large")
    with colA:
        en_text = st.text_area("English input", height=160, placeholder="e.g. I went to work by car today.")
        add_to_vocab = st.checkbox("Add main line to my vocab deck", value=True)
        btn_enja = st.button("Translate →", use_container_width=True)
    with colB:
        out_enja = st.empty()

    if btn_enja:
        if not en_text.strip():
            st.warning("Please enter some English text.")
        else:
            prompt = (
                "Translate the following English text to **natural Japanese**, then also provide:\n"
                "- Kana (hiragana/katakana)\n"
                "- Romaji\n"
                "- Brief grammar / word-choice notes\n\n"
                "Use this exact format (no extra text):\n"
                "Japanese:\nKana:\nRomaji:\nNotes:\n\n"
                f"Text: {en_text.strip()}"
            )
            with st.spinner("Thinking…"):
                content = call_llm(prompt, temperature=temperature)
            out_enja.markdown(content)

            if add_to_vocab and content:
                ja = kana = romaji = note = ""
                for line in content.splitlines():
                    low = line.lower().strip()
                    if low.startswith("japanese:"):
                        ja = line.split(":", 1)[1].strip()
                    elif low.startswith("kana:"):
                        kana = line.split(":", 1)[1].strip()
                    elif low.startswith("romaji:"):
                        romaji = line.split(":", 1)[1].strip()
                    elif low.startswith("notes:"):
                        note = line.split(":", 1)[1].strip()
                if ja:
                    st.session_state.vocab.append(
                        {"ja": ja, "kana": kana, "romaji": romaji, "en": en_text.strip(), "note": note}
                    )
                    st.success("Added to your vocab deck ✅")

# === TAB 2: JA -> EN ===
with tab2:
    st.subheader("Japanese → English (with grammar breakdown)")
    colA, colB = st.columns([2, 3], gap="large")
    with colA:
        ja_text = st.text_area("Japanese input (kanji/kana ok)", height=160, placeholder="e.g. 今日は車で会社に行きました。")
        btn_jaen = st.button("Translate →", use_container_width=True, key="jaen_btn")
    with colB:
        out_jaen = st.empty()

    if btn_jaen:
        if not ja_text.strip():
            st.warning("Please enter Japanese text.")
        else:
            prompt = (
                "Translate this Japanese sentence into clear English. Then provide:\n"
                "- Word-by-word gloss (key words with meanings)\n"
                "- Grammar/particles explanation\n\n"
                "Use this exact format (no extra text):\n"
                "English:\nGloss:\nGrammar/Notes:\n\n"
                f"Japanese: {ja_text.strip()}"
            )
            with st.spinner("Thinking…"):
                content = call_llm(prompt, temperature=temperature)
            out_jaen.markdown(content)

# === TAB 3: Example Sentences ===
with tab3:
    st.subheader("Generate Example Sentences")
    colA, colB = st.columns([2, 3], gap="large")
    with colA:
        topic = st.text_input("Word / Topic", placeholder="e.g. 食べる / to eat")
        count = st.number_input("How many?", 3, 15, 5, 1)
        btn_examples = st.button("Generate", use_container_width=True)
    with colB:
        out_examples = st.empty()

    if btn_examples:
        if not topic.strip():
            st.warning("Please enter a word or topic.")
        else:
            prompt = (
                f"Create {count} useful example sentences around '{topic.strip()}'.\n"
                "Return each line as exactly: Japanese | Kana | Romaji | English\n"
                "Keep them at JLPT N5–N4 level and vary the grammar."
            )
            with st.spinner("Generating…"):
                content = call_llm(prompt, temperature=max(0.3, temperature))
            out_examples.code(content)

# === TAB 4: JLPT Quiz ===
with tab4:
    st.subheader("JLPT Multiple-Choice Quiz")
    col1, col2, col3 = st.columns([1,1,2])
    with col1:
        level = st.selectbox("Level", ["N5", "N4", "N3", "N2", "N1"], index=0)
    with col2:
        q_count = st.number_input("Questions", 3, 20, 5, 1)
    with col3:
        start_quiz = st.button("Start / Reset Quiz", use_container_width=True)

    if start_quiz:
        prompt = (
            "Create a multiple-choice Japanese quiz.\n"
            f"Level: {level}. Questions: {q_count}.\n"
            "Mix vocab/kanji/particles/simple grammar.\n"
            "Return STRICT JSON with this schema (no extra text):\n"
            "{ \"questions\": [\n"
            "  {\"question\": \"... (Japanese) ...\",\n"
            "   \"choices\": [\"A ...\", \"B ...\", \"C ...\", \"D ...\"],\n"
            "   \"answer\": \"A\",\n"
            "   \"explanation\": \"English explanation\"\n"
            "  }\n"
            "]}"
        )
        with st.spinner("Building quiz…"):
            raw = call_llm(prompt, temperature=0.35)
        try:
            data = parse_quiz_json(raw)
            qs = data.get("questions", [])
            if not qs:
                raise ValueError("No questions found.")
            st.session_state.quiz = {
                "questions": qs,
                "index": 0,
                "score": 0,
                "done": False,
                "selected": None
            }
            st.success("Quiz ready! Scroll down to begin.")
        except Exception as e:
            st.error(f"Couldn't parse quiz. Try again. ({e})")

# Show the JLPT quiz questions, capture answers, and score (outside tabs to persist)
quiz = st.session_state.get("quiz", None)
if quiz and quiz.get("questions") and not quiz.get("done", False):
    q = quiz["questions"][quiz["index"]]
    st.markdown(f"**JLPT Q{quiz['index']+1} / {len(quiz['questions'])}:** {q.get('question','')}")
    opts = q.get("choices", [])
    labels = ["A","B","C","D"]

    selected = st.radio(
        "Choose one:", labels, index=None, horizontal=True,
        captions=opts if len(opts) == 4 else None, key=f"jlpt_q_{quiz['index']}"
    )
    c1, c2 = st.columns([1,1])
    with c1:
        submit = st.button("Submit", type="primary", key=f"jlpt_submit_{quiz['index']}")
    with c2:
        skip = st.button("Skip", key=f"jlpt_skip_{quiz['index']}")

    if "score" not in quiz:
        quiz["score"] = 0

    if submit and selected is not None:
        correct = (q.get("answer","") or "").strip().upper()
        if selected == correct:
            quiz["score"] += 1
            st.success("✅ Correct!")
        else:
            st.error(f"❌ Incorrect. Correct answer: {correct}")
        if q.get("explanation"):
            st.info(f"Explanation: {q['explanation']}")
        quiz["index"] += 1
        if quiz["index"] >= len(quiz["questions"]):
            quiz["done"] = True
            st.balloons()

    if skip:
        quiz["index"] += 1
        if quiz["index"] >= len(quiz["questions"]):
            quiz["done"] = True

if quiz and quiz.get("done"):
    st.markdown(f"### — JLPT Quiz Finished —  \n**Score:** {quiz.get('score',0)} / {len(quiz['questions'])}")

# === TAB 5: My Deck + Practice ===
with tab5:
    st.subheader("Add words you want to memorize, then practice from your deck")

    # --- Add new vocab item form ---
    with st.expander("➕ Add a new vocab item", expanded=True):
        c1, c2 = st.columns(2)
        with c1:
            form_ja = st.text_input("Japanese (kanji/kana)", placeholder="例：食べる / 会社")
            form_kana = st.text_input("Kana (hiragana/katakana)", placeholder="たべる / かいしゃ")
            form_romaji = st.text_input("Romaji", placeholder="taberu / kaisha")
        with c2:
            form_en = st.text_input("English meaning", placeholder="to eat / company")
            form_note = st.text_input("Note (optional)", placeholder="verb group / polite form etc.")
        add_btn = st.button("Add to Deck", type="primary")

        if add_btn:
            if not form_ja and not form_en:
                st.warning("Please fill at least Japanese and English.")
            else:
                st.session_state.vocab.append({
                    "ja": form_ja.strip(),
                    "kana": form_kana.strip(),
                    "romaji": form_romaji.strip(),
                    "en": form_en.strip(),
                    "note": form_note.strip(),
                })
                st.success("Added ✅")

    st.write("")

    # --- Show current deck ---
    st.markdown("### 📚 Your Deck")
    if st.session_state.vocab:
        st.dataframe(st.session_state.vocab, use_container_width=True)
    else:
        st.info("Your deck is empty. Add items above, or save from the other tabs.")

    st.write("---")

    # -------- Flashcards (deck-only) --------
    st.markdown("### 🃏 Flashcards (from your deck)")
    if len(st.session_state.vocab) < 1:
        st.caption("Add at least 1 item to start flashcards.")
    else:
        fc_cols = st.columns([1,1,1])
        with fc_cols[0]:
            if st.button("Start / Shuffle"):
                st.session_state.fc_order = list(range(len(st.session_state.vocab)))
                random.shuffle(st.session_state.fc_order)
                st.session_state.fc_index = 0
                st.session_state.fc_show_answer = False

        with fc_cols[1]:
            if st.button("Show Answer"):
                st.session_state.fc_show_answer = True

        with fc_cols[2]:
            if st.button("Next Card"):
                if st.session_state.fc_order:
                    st.session_state.fc_index = (st.session_state.fc_index + 1) % len(st.session_state.fc_order)
                    st.session_state.fc_show_answer = False

        if st.session_state.fc_order:
            idx = st.session_state.fc_order[st.session_state.fc_index]
            item = st.session_state.vocab[idx]
            st.markdown(f"**Card {st.session_state.fc_index+1} / {len(st.session_state.fc_order)}**")
            st.markdown(f"#### {item.get('ja','')}")
            st.caption(item.get("kana",""))
            st.caption(item.get("romaji",""))
            if st.session_state.fc_show_answer:
                st.success(f"**Meaning:** {item.get('en','')}")
                if item.get("note"):
                    st.info(f"Note: {item['note']}")
        else:
            st.caption("Click **Start / Shuffle** to begin.")

    st.write("---")

    # -------- Multiple-choice Quiz (deck-only) --------
    st.markdown("### 📝 Multiple-choice Quiz (from your deck)")

    def build_deck_quiz(num_q=5, mode="ja→en"):
        """
        mode: 'ja→en' asks English for a Japanese prompt,
              'en→ja' asks Japanese for an English prompt.
        """
        deck = st.session_state.vocab[:]
        if len(deck) < 4:
            return []

        questions = []
        indices = list(range(len(deck)))
        random.shuffle(indices)
        indices = indices[:max(num_q, 1)]

        for i in indices:
            correct = deck[i]
            others = [deck[j] for j in range(len(deck)) if j != i]
            distractors = random.sample(others, min(3, len(others)))

            if mode == "ja→en":
                q_text = correct.get("ja","")
                answer = correct.get("en","")
                choices = [answer] + [d.get("en","") for d in distractors]
            else:
                q_text = correct.get("en","")
                answer = correct.get("ja","")
                choices = [answer] + [d.get("ja","") for d in distractors]

            random.shuffle(choices)
            questions.append({"q": q_text, "a": answer, "choices": choices, "mode": mode})
        return questions

    dq_cols = st.columns([1,1,1,1])
    with dq_cols[0]:
        dq_mode = st.selectbox("Question Style", ["ja→en", "en→ja"], index=0)
    with dq_cols[1]:
        dq_num = st.number_input("Deck Questions", min_value=3, max_value=30, value=5, step=1)
    with dq_cols[2]:
        start_deck_quiz = st.button("Start Deck Quiz")
    with dq_cols[3]:
        reset_deck_quiz = st.button("Reset Deck Quiz")

    if start_deck_quiz:
        st.session_state.dq_questions = build_deck_quiz(num_q=int(dq_num), mode=dq_mode)
        st.session_state.dq_index = 0
        st.session_state.dq_score = 0
        st.session_state.dq_done = False

    if reset_deck_quiz:
        st.session_state.dq_questions = []
        st.session_state.dq_index = 0
        st.session_state.dq_score = 0
        st.session_state.dq_done = False

    if st.session_state.dq_questions and not st.session_state.dq_done:
        q = st.session_state.dq_questions[st.session_state.dq_index]
        st.markdown(f"**Deck Q{st.session_state.dq_index+1}/{len(st.session_state.dq_questions)}**")
        st.markdown(f"**Prompt:** {q['q']}")
        ans = st.radio("Choose one:", q["choices"], index=None, horizontal=False,
                       key=f"dq_radio_{st.session_state.dq_index}")

        csub1, csub2 = st.columns([1,1])
        with csub1:
            submit_q = st.button("Submit", key=f"dq_submit_{st.session_state.dq_index}", type="primary")
        with csub2:
            skip_q = st.button("Skip", key=f"dq_skip_{st.session_state.dq_index}")

        if submit_q and ans is not None:
            if ans == q["a"]:
                st.session_state.dq_score += 1
                st.success("✅ Correct!")
            else:
                st.error(f"❌ Incorrect. Correct answer: {q['a']}")
            st.session_state.dq_index += 1
            if st.session_state.dq_index >= len(st.session_state.dq_questions):
                st.session_state.dq_done = True

        if skip_q:
            st.session_state.dq_index += 1
            if st.session_state.dq_index >= len(st.session_state.dq_questions):
                st.session_state.dq_done = True

    if st.session_state.dq_questions and st.session_state.dq_done:
        st.markdown(
            f"### — Deck Quiz Finished —  \n**Score:** "
            f"{st.session_state.dq_score} / {len(st.session_state.dq_questions)}"
        )
        st.balloons()

    st.write("---")

    # -------- Optional: Generate practice from my vocab --------
    st.markdown("### ✨ Generate sentences using ONLY my saved words")
    if st.session_state.vocab:
        joined = ", ".join(
            [f"{v.get('ja','')} ({v.get('en','')})"
             for v in st.session_state.vocab if v.get('ja') and v.get('en')]
        )
        gen_n = st.number_input("How many sentences?", 3, 20, 6, 1)
        go_gen = st.button("Generate Sentences from My Deck")
        if go_gen:
            prompt = (
                "Using ONLY the following vocabulary list (use their forms flexibly but do not introduce unrelated words), "
                "write concise, beginner-friendly example sentences for Japanese learners.\n"
                f"Vocab: {joined}\n"
                f"Create {int(gen_n)} lines. Each line format: Japanese | Kana | Romaji | English\n"
                "Keep to JLPT N5–N4 grammar where possible."
            )
            with st.spinner("Generating…"):
                out = call_llm(prompt, temperature=0.4)
            st.code(out)
    else:
        st.caption("Add items to your deck to use this.")

# ---------- Vocab Deck (footer) ----------
st.write("---")
st.subheader("🗂️ My Vocab Deck")
if st.session_state.vocab:
    st.dataframe(st.session_state.vocab, use_container_width=True)
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=["ja","kana","romaji","en","note"])
    writer.writeheader()
    writer.writerows(st.session_state.vocab)
    st.download_button(
        label="⬇️ Download vocab.csv",
        data=output.getvalue().encode("utf-8-sig"),
        file_name="vocab.csv",
        mime="text/csv"
    )
else:
    st.caption("Your deck is empty. Add items from the tabs above!")
