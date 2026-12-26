import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clipper import ai, config, editorial
from clipper.captions import cues_for, parse_srt, to_srt
from clipper.editorial import evidence_score
from clipper.layout import bounded_parts, layout_filters, move_cues
from clipper.selection import action_moments, cut_pauses, drop_overlaps, phrases, shortlist, speech_moments
from clipper.transcribe import join_hyphens


def say(text, start=0.0, step=.4):
    return [[round(start + i * step, 2), round(start + i * step + .3, 2), w] for i, w in enumerate(text.split())]


class SelectionTests(unittest.TestCase):
    def test_phrases_split_on_sentence_end_and_on_pause(self):
        self.assertEqual(len(phrases([[0, .3, "Hi."], [.4, .7, "how"], [2, 2.2, "are"]])), 3)

    def test_silence_gives_nothing(self):
        self.assertEqual(speech_moments([], [0] * 60, [.01] * 60, 60), [])

    def test_finds_stories_of_the_right_length(self):
        text = ("Yesterday I tried to fix my old bike at home. I took the whole wheel apart on the kitchen floor. "
                "Wait, what is this screw doing here? Nobody knows where it goes, and the bike still works! ") * 4
        words = say(text)
        length = int(words[-1][1]) + 2
        found = speech_moments(words, [1] * length, [.02] * length, length)
        self.assertTrue(found)
        for m in found:
            self.assertTrue(11 <= m["end"] - m["start"] <= 90)

    def test_better_version_of_one_story_wins(self):
        early = {"start": 10, "end": 50, "score": 4, "editor_score": 4}
        full = {"start": 30, "end": 80, "score": 3, "editor_score": 5}
        other = {"start": 90, "end": 120, "score": 3, "editor_score": 4}
        self.assertEqual(drop_overlaps([early, full, other]), [full, other])

    def test_pause_is_cut_only_when_nothing_moves(self):
        words = [[1, 1.5, "one"], [5, 5.5, "two"]]
        self.assertEqual(len(cut_pauses(words, [0] * 10, 10)), 2)
        self.assertEqual(len(cut_pauses(words, [0, 0, 0, 40, 0, 0, 0, 0, 0, 0], 10)), 1)

    def test_action_needs_sound_and_motion_together(self):
        loud = [.02] * 60
        loud[30] = .2
        moving = [0] * 60
        self.assertEqual(action_moments(moving, loud, 60, []), [])
        moving[30] = 20
        self.assertEqual(len(action_moments(moving, loud, 60, [])), 1)

    def test_long_video_is_limited(self):
        moments = [{"start": i * 60, "score": i} for i in range(30)]
        kept = shortlist(moments, 1800)
        self.assertEqual(len(kept), 4)
        self.assertLessEqual(sum(m["start"] < 600 for m in kept), 2)


class EditorTests(unittest.TestCase):
    TEXT = "I bought a chair online. When it arrived, it was made for a doll!"
    GOOD = {"id": 0, "score": 5, "setup": "bought a chair online", "payoff": "made for a doll",
            "title": "The chair was a bit too small"}

    def test_real_quotes_pass(self):
        self.assertEqual(evidence_score(self.GOOD, self.TEXT)[0], 5)

    def test_invented_or_reversed_quotes_fail(self):
        self.assertEqual(evidence_score({**self.GOOD, "payoff": "everybody laughed"}, self.TEXT)[0], 0)
        self.assertEqual(evidence_score({**self.GOOD, "setup": "made for a doll", "payoff": "bought a chair"}, self.TEXT)[0], 0)

    def answers(self, *texts):
        """Patch the AI server to give these answers one after another."""
        replies = [{"choices": [{"message": {"content": t}}]} for t in texts]
        return patch.multiple(config, MOCK_AI=False), patch.object(ai, "_post", side_effect=replies)

    def test_scout_ignores_impossible_lines(self):
        lines = [(0, 5, "One."), (5, 10, "Two."), (10, 15, "Three.")]
        with patch.object(ai, "chat", return_value='{"first": 0, "last": 2} {"first": 2, "last": 7} {"first": "a"}'):
            self.assertEqual(editorial.scout(lines), [(0, 2)])

    def test_edges_must_keep_both_quotes(self):
        lines = [(0, 5, "Old topic."), (5, 10, "I bought a chair online."), (10, 15, "It was made for a doll!"),
                 (15, 20, "Next.")]
        quotes = ("bought a chair", "made for a doll")
        with patch.object(ai, "chat", return_value='{"first": 1, "last": 2}'):
            self.assertEqual(editorial.trim(lines, "Chair", quotes), (1, 2))
        for bad in ('{"first": 2, "last": 3}', '{"first": 1, "last": 9}', "no json"):
            with patch.object(ai, "chat", return_value=bad):
                self.assertIsNone(editorial.trim(lines, "Chair", quotes))

    def test_two_rounds_decide_together(self):
        def verdict(first, second):
            real, server = self.answers(*(json.dumps({"items": [{**self.GOOD, "score": n}]}) for n in (first, second)))
            with real, server:
                return editorial.review([self.TEXT])[0]
        self.assertEqual(verdict(5, 4)[0], 4.5)
        self.assertEqual(verdict(3, 4)[0], 3.5)
        self.assertTrue(verdict(3, 4)[3])                       # accepted, with quotes
        self.assertFalse(verdict(4, 2)[3])                      # one good score is not enough

    def test_one_broken_row_is_asked_again_and_the_rest_is_kept(self):
        broken = json.dumps({"items": [self.GOOD]})[:-2] + ', {" "id": 1, "score": 4}]}'
        real, server = self.answers(broken, json.dumps({"items": [{**self.GOOD, "id": 1}]}),
                                    json.dumps({"items": [self.GOOD, {**self.GOOD, "id": 1}]}))
        with real, server as post:
            self.assertEqual([r[0] for r in editorial.review([self.TEXT] * 2)], [5, 5])
        asked = json.loads(post.call_args_list[1].kwargs["json"]["messages"][1]["content"])
        self.assertEqual([t["id"] for t in asked], [1])

    def test_unreadable_answers_are_an_error_not_an_empty_result(self):
        real, server = self.answers("sorry", "no", "sorry", "no")
        with real, server, self.assertRaises(RuntimeError):
            editorial.review([self.TEXT])

    def test_thinking_text_is_ignored(self):
        real, server = self.answers(*['<think>{"id": 0, "score": 1}</think>' + json.dumps({"items": [self.GOOD]})] * 2)
        with real, server:
            self.assertEqual(editorial.review([self.TEXT])[0][0], 5)


class CaptionTests(unittest.TestCase):
    def test_srt_round_trip(self):
        cues = [[0, 1.5, "Hello"], [1.6, 3, "there"]]
        self.assertEqual(parse_srt(to_srt(cues), 3), cues)

    def test_overlapping_srt_is_refused(self):
        with self.assertRaises(ValueError):
            parse_srt(to_srt([[0, 2, "a"], [1, 3, "b"]]), 3)

    def test_captions_skip_the_cut_pause(self):
        cues = cues_for([[1, 1.5, "one."], [5, 5.5, "two."]], [[1, 2], [5, 6]])
        self.assertEqual(cues, [[0, .5, "one."], [1, 1.5, "two."]])

    def test_corrected_caption_survives_new_edges(self):
        self.assertEqual(move_cues([[2.25, 4.5, "fixed"]], [[2, 4], [6, 9]], [[7, 9]]), [[0, 1.5, "fixed"]])


class TranscriptTests(unittest.TestCase):
    def test_hyphenated_word_is_joined_but_a_dash_is_not(self):
        words = [[0, .3, "well"], [.3, .6, "-known"], [.7, .8, "-"], [.9, 1.2, "fact"]]
        self.assertEqual([w[2] for w in join_hyphens(words)], ["well-known", "-", "fact"])


class LayoutTests(unittest.TestCase):
    def test_new_edges_keep_the_cut_pause(self):
        self.assertEqual(bounded_parts([[2, 4], [6, 9]], 1, 10, 12), [[1, 4], [6, 10]])

    def test_edges_outside_the_video_are_refused(self):
        with self.assertRaises(ValueError):
            bounded_parts([[2, 4]], 0, 20, 12)

    def test_area_outside_the_frame_is_refused(self):
        with self.assertRaises(ValueError):
            layout_filters({"top": [.5, 0, .6, .4], "bottom": [0, 0, .5, .5]})


class RulesTests(unittest.TestCase):
    def test_saved_rules_replace_defaults(self):
        with tempfile.TemporaryDirectory() as d, patch.object(config, "DATA_DIR", Path(d)):
            self.assertEqual(editorial.rules(), editorial.DEFAULT_RULES)
            (Path(d) / "rules.json").write_text(json.dumps(["Only jokes"]))
            self.assertEqual(editorial.rules(), ["Only jokes"])
