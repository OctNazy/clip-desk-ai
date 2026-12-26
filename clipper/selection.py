"""Find clip candidates with plain rules, before any LLM call.

Speech: every run of whole phrases 11-90 s long gets a score (vocabulary, reactions, loudness, motion,
a clean start and end). The best runs go to the AI editor. They may overlap a little, so the editor can
compare two versions of one story; drop_overlaps() keeps the better one afterwards.
Action: a loudness peak close to a motion peak.
Words are [start, end, word]; motion and volume are lists with one value per second.
"""
import math
import re

import numpy as np

REACTION = re.compile(r"\b(wow|whoa|wait|what|no way|oh my|crazy|unbelievable|haha\w*|"
                      r"ого|жесть|капець|капец|серйозно|серьезно|чекай|стоп|дивись|смотри|ахах\w*)\b", re.I)
END = re.compile(r"[.!?…][\"»”]?\s*$")

MIN_SPAN, MAX_SPAN, GOOD_SPAN = 11, 90, 40     # seconds
MAX_OVERLAP = .6                # of the shorter moment, before the AI editor
PER_MINUTE = .5                 # how many speech candidates the editor gets
MAX_SILENCE = 4                 # a longer pause splits the story
MIN_SCORE = 2.4


def phrases(words):
    lines, group = [], []
    for word in words:
        if group and (word[0] - group[-1][1] > .62 or END.search(group[-1][2]) or word[0] - group[0][0] >= 5):
            lines.append(group)
            group = []
        group.append(word)
    if group:
        lines.append(group)
    return lines


def _speech_score(text, span, motion, loudness):
    return (min(2, len(set(text.lower().split())) / 14)
            + min(1.5, len(REACTION.findall(text)) * .8)
            + min(1, motion / 25)
            + min(1, max(0, loudness - 1) / 3)
            + float(bool(END.search(text)))
            + .55 * ("?" in text)
            - abs(GOOD_SPAN - span) / 60)


def _overlap(a, b):
    shared = min(a["end"], b["end"]) - max(a["start"], b["start"])
    return shared / min(a["end"] - a["start"], b["end"] - b["start"])


def drop_overlaps(moments):
    """After the editor: of two versions of one story keep the one with the higher score."""
    out = []
    for m in sorted(moments, key=lambda m: (-m.get("editor_score", 0), -m["score"])):
        if all(_overlap(m, kept) <= 0 for kept in out):
            out.append(m)
    return out


def cut_pauses(words, motion, duration):
    """Intervals to keep: silences over 1.5 s are removed unless something moves on screen."""
    parts, left = [], max(0, words[0][0] - .18)
    for prev, nxt in zip(words, words[1:]):
        if nxt[0] - prev[1] > 1.5 and max(motion[int(prev[1]):math.ceil(nxt[0])] or [0]) < 12:
            parts.append([round(left, 2), round(prev[1] + .22, 2)])
            left = nxt[0] - .18
    parts.append([round(left, 2), min(duration, round(words[-1][1] + 1.1, 2))])
    return parts


def speech_moments(words, motion, volume, duration):
    lines = phrases(words)
    floor = max(.008, float(np.median(volume))) if volume else .008
    candidates = []
    for i in range(len(lines)):
        start = lines[i][0][0]
        clean = i == 0 or END.search(lines[i - 1][-1][2]) or start - lines[i - 1][-1][1] > .62
        for j in range(i, len(lines)):
            if j > i and lines[j][0][0] - lines[j - 1][-1][1] > MAX_SILENCE:
                break
            end = lines[j][-1][1]
            if end - start > MAX_SPAN:
                break
            spoken = [w for line in lines[i:j + 1] for w in line]
            if end - start < MIN_SPAN or len(spoken) < 10:
                continue
            a, b = int(start), max(int(end), int(start) + 1)
            score = _speech_score(" ".join(w[2] for w in spoken), end - start, max(motion[a:b] or [0]),
                                  max(volume[a:b] or [0]) / floor) - (0 if clean else .8)
            if score >= MIN_SCORE:
                candidates.append((score, i, j))
    chosen, limit = [], math.ceil(duration / 60 * PER_MINUTE)
    for score, first, last in sorted(candidates, key=lambda c: -c[0]):
        end = lines[last][-1][1]
        start = lines[first][0][0]
        while (first > 0 and start - lines[first - 1][0][0] <= 15 and end - lines[first - 1][0][0] <= MAX_SPAN
               and lines[first][0][0] - lines[first - 1][-1][1] <= MAX_SILENCE):
            first -= 1                          # up to 15 s of context before the moment
        start = lines[first][0][0]
        while (not END.search(lines[last][-1][2]) and last + 1 < len(lines)
               and lines[last + 1][-1][1] - start <= MAX_SPAN
               and lines[last + 1][0][0] - lines[last][-1][1] <= MAX_SILENCE):
            last += 1                           # let the sentence finish
        end = lines[last][-1][1]
        if any(_overlap({"start": start, "end": end}, c) > MAX_OVERLAP for c in chosen):
            continue
        used = [w for line in lines[first:last + 1] for w in line]
        chosen.append({"kind": "speech", "start": start, "end": end, "score": round(score, 2),
                       "parts": cut_pauses(used, motion, duration), "text": " ".join(w[2] for w in used)})
        if len(chosen) == limit:
            break
    return sorted(chosen, key=lambda c: c["start"])


def action_moments(motion, volume, duration, taken):
    """At most one loud and fast moment per 90 s that does not overlap a speech moment."""
    found = []
    if duration < 12:
        return found
    for block in range(0, len(volume), 90):
        stop = min(block + 90, len(volume))
        floor = max(.01, float(np.median(volume[block:stop])))
        peaks = []
        for t in range(block, stop):
            nearby = max(motion[max(0, t - 2):t + 3] or [0])
            if volume[t] / floor >= 1.65 and nearby >= 5:
                peaks.append((volume[t] / floor + min(2, nearby / 14), t))
        for strength, t in sorted(peaks, reverse=True):
            start, end = max(0, t - 5), min(duration, t + 9)
            if any(start < c["end"] + 1 and end + 1 > c["start"] for c in taken + found):
                continue
            found.append({"kind": "action", "start": start, "end": end, "score": round(min(4, strength), 2),
                          "parts": [[start, end]], "text": "", "reason": "A loudness peak together with motion."})
            break
    return found


def shortlist(moments, duration):
    """Long videos: no more than 2 moments per 10 minutes and about 1 per 7.5 minutes overall."""
    if duration < 900:
        return sorted(moments, key=lambda c: c["start"])
    out, limit = [], math.ceil(duration / 450)
    for c in sorted(moments, key=lambda c: -c["score"]):
        if sum(x["start"] // 600 == c["start"] // 600 for x in out) < 2 and len(out) < limit:
            out.append(c)
    return sorted(out, key=lambda c: c["start"])


def words_between(words, start, end):
    return [w for w in words if start <= (w[0] + w[1]) / 2 < end]
