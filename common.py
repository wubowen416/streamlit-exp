import json
import random
import time
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

HERE = Path(__file__).parent
STIM = json.load(open(HERE / "stimuli.json", encoding="utf-8"))
# Audio on S3 (public read).
AUDIO_BASE = "https://wu-cloud-bucket.s3.ap-northeast-3.amazonaws.com"
COLLECTION = "261211-llm-el-vc-mos"
# True: both clips must be played to the end before answering (seeking ahead is blocked).
# False: answers are allowed at once and the seek bar is free (for testing the page).
REQUIRE_FULL_PLAY = True
PASSPHRASE = "こうとう"  # 4 hiragana for CrowdWorks

OPTIONS = ["A", "ややA", "どちらとも言えない", "ややB", "B"]
QUESTIONS = {
    "natural": "**自然さ**について、どちらの方が人の自然な発話のように聞こえますか？",
    "intel": "**聞き取りやすさ**について、表示された文の内容がよりはっきり聞き取れるのはどちらですか？"
             "（自然さや音質は気にせず、内容が聞き取れるかどうかだけで判断してください）",
}
WARN_RELOAD = "ページを更新したりタブを閉じたりしないでください。入力済みのデータが失われます。"

# Audio player that reports back when the clip was played to the end (see components/audio_gate/index.html).
audio_gate = components.declare_component("audio_gate", path=str(HERE / "components/audio_gate"))


def url(file):
    """stimuli.json path audio/... -> S3 URL; ?t= avoids a stale cached file after the audio is replaced."""
    t = st.session_state.setdefault("url_t", int(time.time()))
    return f"{AUDIO_BASE}/{STIM['s3_prefix']}/{file[len('audio/'):]}?t={t}"


def ruby(sentence_id):
    """The sentence as HTML with the readings of hard words as furigana: <ruby>東寺<rt>とうじ</rt></ruby>."""
    t = STIM["text"][sentence_id]
    for w, r in sorted(STIM["readings"].get(sentence_id, {}).items(), key=lambda x: -len(x[0])):
        t = t.replace(w, f"<ruby>{w}<rt>{r}</rt></ruby>")
    return t


def pairs(part):
    """The pairs of one section, in the order shown:
    1 practice pair, then the 10 test pairs (QVC-EL vs proposed, same sentence and speaker) in random order with the
    attention-check pair at a random position (never the first). swap=False means audio A = QVC-EL and audio B =
    proposed, swap=True the other way round; exactly 5 of the 10 test pairs are swapped (which ones is random). Every listener gets the same 10 pairs."""
    by_sent = {}
    for it in STIM["items"]:
        by_sent.setdefault(it["sentence"], {})[it["role"]] = it
    swaps = [True, False] * (len(by_sent) // 2)  # 5 pairs with QVC-EL as A, 5 with the proposed system as A
    random.shuffle(swaps)
    test = []
    for (s, d), swap in zip(by_sent.items(), swaps):
        test.append({"kind": "test", "sentence": s, "speaker": d["baseline"]["speaker"],
                     "baseline": d["baseline"]["file"], "proposed": d["proposed"]["file"], "swap": swap})
    random.shuffle(test)
    chk = STIM["checks"][part]
    test.insert(random.randint(1, len(test)),
                {"kind": "check", "a": chk["a"], "b": chk["b"], "answer": chk["answer"]})
    p = STIM["practice"]
    practice = {"kind": "practice", "baseline": p["a"], "proposed": p["b"], "text": p["text"],
                "swap": random.random() > 0.5}
    return [practice] + test


def files_ab(pair):
    """(file of audio A, file of audio B) as shown on the page."""
    if pair["kind"] == "check":
        return pair["a"], pair["b"]
    if pair["swap"]:
        return pair["proposed"], pair["baseline"]
    return pair["baseline"], pair["proposed"]


def preference(pair, choice):
    """Choice on the page -> preference for the proposed system: +2 (strongly proposed) ... -2 (strongly QVC-EL).
    Without swap B is the proposed system, so "B" = +2; with swap the sign flips."""
    value = {"A": -2, "ややA": -1, "どちらとも言えない": 0, "ややB": 1, "B": 2}[choice]
    return -value if pair["swap"] else value


def run_part(part, title, next_page):
    """One section: practice pair, then the test pairs. Answers stay in st.session_state; the whole section goes
    to st.session_state["log"][part] at the end (written to Firestore on the last page, as the earlier experiments)."""
    ss = st.session_state
    if f"{part}_pairs" not in ss:
        ss[f"{part}_pairs"] = pairs(part)
        ss[f"{part}_idx"] = 0
        ss[f"{part}_main"] = False
        ss[f"{part}_t0"] = time.time()
    prs = ss[f"{part}_pairs"]
    n_main = sum(p["kind"] == "test" for p in prs)  # 10: the progress counts the test pairs only

    st.title(title)
    st.warning(WARN_RELOAD)
    bar = st.progress(0.0, text="練習")

    def on_next(i, plays):
        p = prs[i]
        p["choice"] = ss[f"{part}_choice_{i}"]
        if p["kind"] != "check":
            p["pref_proposed"] = preference(p, p["choice"])
        p["plays_a"], p["plays_b"] = plays
        p["seconds"] = round(time.time() - ss[f"{part}_t0"], 1)
        p["trial"] = i
        ss[f"{part}_idx"] = i + 1
        ss[f"{part}_t0"] = time.time()

    def start_main():
        ss[f"{part}_main"] = True
        ss[f"{part}_t0"] = time.time()

    @st.fragment
    def frag():
        i = ss[f"{part}_idx"]
        if i == len(prs):  # section finished
            ss.setdefault("log", {})[part] = prs
            st.switch_page(next_page)
        p = prs[i]
        if p["kind"] != "practice" and not ss[f"{part}_main"]:  # between practice and test pairs
            st.success("練習は終わりです。ここから本番です。")
            st.button("本番を始める", on_click=start_main, type="primary")
            return
        done = sum(q["kind"] == "test" for q in prs[:i])  # test pairs answered so far (check pair not counted)
        if p["kind"] == "practice":
            bar.progress(0.0, text="練習")
        else:
            bar.progress(done / n_main, text=f"進捗: {done}/{n_main}")
        with st.container(border=True):
            if p["kind"] == "practice":
                st.subheader("練習")
            elif p["kind"] == "test":
                st.subheader(f"{done + 1} / {n_main}")
            # the check pair has no number, so the numbers of the test pairs stay 1..10
            if part == "intel":  # the sentence is shown only in the intelligibility section
                if p["kind"] == "check":
                    shown = "音声の指示に従って回答してください。"
                else:
                    shown = "発話内容：" + (p["text"] if p["kind"] == "practice" else ruby(p["sentence"]))
                st.markdown(
                    "<div style='font-size:1.25rem;line-height:2.1;padding:.6rem .9rem;"
                    f"border:1px solid rgba(128,128,128,.5);border-radius:6px'>{shown}</div>",
                    unsafe_allow_html=True,
                )
            st.text("音声AとBを両方とも最後まで聞いてから、質問にお答えください。")
            fa, fb = files_ab(p)
            cols = st.columns(2, border=True)
            heard, plays = [], []
            for col, name, f in [(cols[0], "A", fa), (cols[1], "B", fb)]:
                tid = f"{part}-{i}-{name}"
                with col:
                    st.text(f"音声{name}")
                    val = audio_gate(src=url(f), tid=tid, lock=REQUIRE_FULL_PLAY, key=f"audio-{tid}", default=None)
                ok = not REQUIRE_FULL_PLAY or (bool(val) and val.get("tid") == tid and bool(val.get("ended")))
                heard.append(ok)
                plays.append(val.get("plays") if val else 0)
            choice = st.radio(QUESTIONS[part], OPTIONS, index=None, horizontal=True,
                              key=f"{part}_choice_{i}", disabled=not all(heard))
            st.button(
                "次へ",
                on_click=on_next,
                args=(i, plays),
                disabled=choice is None or not all(heard),
                help="音声AとBを最後まで聞いて、回答を選んでください。" if choice is None or not all(heard) else "",
            )

    frag()
