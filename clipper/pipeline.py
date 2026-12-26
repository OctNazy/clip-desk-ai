"""Video -> signals -> speech -> candidates -> AI editor -> shortlist."""
import json
from pathlib import Path
from typing import Callable

from . import config, editorial, media, selection, signals, vision
from .captions import cues_for
from .transcribe import transcribe

Log = Callable[[str, str], None]          # (step, message)


def _moment(group: list, motion: list, duration: float, score: float = 0) -> dict:
    used = [w for line in group for w in line]
    return {"kind": "speech", "start": used[0][0], "end": used[-1][1], "score": score,
            "parts": selection.cut_pauses(used, motion, duration), "text": " ".join(w[2] for w in used)}


def scout_speech(words: list, motion: list, duration: float, log) -> list[dict]:
    """The rules see loud and lively places, but not where a story begins. Here the AI reads the text in order."""
    if config.MOCK_AI:
        return []
    found, step = [], 300
    for start in range(0, int(duration), step):
        near = selection.phrases(selection.words_between(words, start - 30, start + step + 30))
        if len(near) < 4:
            continue
        log(f"reading minutes {start // 60}-{min(start + step, int(duration)) // 60}")
        for first, last in editorial.scout([(g[0][0], g[-1][1], " ".join(w[2] for w in g)) for g in near]):
            m = _moment(near[first:last + 1], motion, duration)
            if selection.MIN_SPAN <= m["end"] - m["start"] <= selection.MAX_SPAN:
                found.append(m)
    return found


def judge_speech(moments: list[dict], log) -> list[dict]:
    kept = []
    for m, (score, reason, title, quotes) in zip(moments, editorial.review([m["text"] for m in moments], log)):
        if quotes or config.MOCK_AI:
            kept.append({**m, "editor_score": score, "reason": reason, "title": title, "quotes": quotes})
    return kept


def fit_edges(moments: list[dict], words: list, motion: list, duration: float, log) -> list[dict]:
    """The rules find roughly where a story is. The editor sees the lines around it and sets the exact edges."""
    out = []
    for i, m in enumerate(moments, 1):
        if m.get("quotes"):
            log(f"exact edges, {i} of {len(moments)}")
            near = selection.phrases(selection.words_between(words, m["start"] - 40, m["end"] + 20))
            lines = [(g[0][0], g[-1][1], " ".join(w[2] for w in g)) for g in near]
            edges = editorial.trim(lines, m["title"], m["quotes"])
            if edges:
                start, end = lines[edges[0]][0], lines[edges[1]][1]
                if selection.MIN_SPAN <= end - start <= selection.MAX_SPAN:
                    m = {**m, **_moment(near[edges[0]:edges[1] + 1], motion, duration, m["score"])}
        out.append(m)
    return out


def judge_action(video: Path, moments: list[dict], log) -> list[dict]:
    if config.MOCK_AI:
        return [{**m, "title": "Action moment"} for m in moments]
    if not config.VISION_MODEL:
        return []
    kept = []
    for i, m in enumerate(moments, 1):
        log(f"checking frames, {i} of {len(moments)}")
        try:
            title = vision.check(video, m["start"], m["end"])
        except Exception as exc:  # noqa: BLE001 - the speech moments are still worth keeping
            log(f"frame check is unavailable: {exc}")
            break
        if title:
            kept.append({**m, "title": title})
    return kept


def analyse(src: str, work: Path, log: Log = lambda s, m: None) -> tuple[Path, list[dict]]:
    work.mkdir(parents=True, exist_ok=True)
    log("download", "getting the video")
    video = Path(src) if Path(src).is_file() else media.download(src, work)
    media.check_streams(video)
    duration = media.duration(video)

    log("signals", "motion and sound")
    cache = work / "signals.json"
    if not cache.exists():
        cache.write_text(json.dumps(signals.scan(video, duration, lambda m: log("signals", m))))
    motion, volume = json.loads(cache.read_text())

    log("speech", f"speech to text ({duration / 60:.0f} min)")
    words = transcribe(video, work, lambda m: log("speech", m))

    spoken = selection.speech_moments(words, motion, volume, duration)
    action = selection.action_moments(motion, volume, duration, spoken)
    spoken += scout_speech(words, motion, duration, lambda m: log("editor", m))
    log("editor", f"{len(spoken)} speech and {len(action)} action candidates")
    stories = selection.drop_overlaps(judge_speech(spoken, lambda m: log("editor", m)))
    moments = (fit_edges(stories, words, motion, duration, lambda m: log("editor", m))
               + judge_action(video, action, lambda m: log("editor", m)))
    moments = selection.shortlist(selection.drop_overlaps(moments), duration)
    for m in moments:
        # a minute of extra words on both sides: captions stay correct when the edges are moved by hand
        m["words"] = selection.words_between(words, m["start"] - 60, m["end"] + 60)
        m["cues"] = cues_for(m["words"], m["parts"])
    log("editor", f"kept {len(moments)} of {len(spoken) + len(action)} candidates")
    return video, moments
