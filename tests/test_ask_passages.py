"""Synthetic, exact-offset evidence windows. No user records or external models."""

from unittest import TestCase

import ask_passages as passages


def note(body, **changes):
    data = dict(id="synthetic", revision=4, title="登记表", body=body,
                client="lab", record={"topic": "剧场", "branch": "本部", "evidence": "收到回执。"})
    return {**data, **changes}


class Passages(TestCase):
    def test_original_offsets_and_distant_counterevidence_under_a_small_budget(self):
        middle, correction = "飞鱼船票已通过审核。", "更正：飞鱼船票审核未通过。"
        body = "🌙例行清点。\r\n" * 175 + middle + "附录。" * 450 + correction
        src = note(body)
        spans = passages.select([src], "飞鱼船票审核了吗？", budget=320)
        self.assertLessEqual(sum(len(s["body"]) for s in spans), 320)
        self.assertTrue(all(any(line in s["body"] for s in spans) for line in (middle, correction)))
        self.assertEqual(src, note(body))
        for span in spans:
            start = span["_start"]
            self.assertEqual(span, dict(src, _start=start, _partial=True,
                                       body=body[start:start + len(span["body"])]))
        only, = passages.select([src], "飞鱼船票审核了吗？", limit=1)
        self.assertTrue(only["_partial"])

    def test_reformulation_locates_an_unpunctuated_late_statement(self):
        target = "纸鸢骨架使用薄竹片"
        src = note("甲" * 3238 + target + "乙" * 304)
        hit, = passages.select([src], "室外教具怎么做？", probes=("纸鸢骨架",), budget=260, limit=1)
        self.assertIn(target, hit["body"])
        self.assertGreater(hit["_start"], 2900)
        self.assertEqual(src["body"][hit["_start"]:hit["_start"] + len(hit["body"])], hit["body"])

    def test_original_identifier_beats_a_distractor_and_duplicate_boilerplate(self):
        wanted = "戏单 Q-18 定于十二月印刷。"
        src = note("戏单 Q-19 印刷已撤回。" * 70 + "日常清点。" * 70 + wanted + "附件。" * 325)
        chosen, = passages.select([src], "戏单 Q-18 何时印刷？", probes=("Q-19",), limit=1)
        self.assertIn(wanted, chosen["body"])

    def test_whole_source_screening_before_cutting_and_round_robin_diversity(self):
        short = note("食堂开放到七点。", id="s")
        long = note("食堂开放安排。" * 300)
        blocked = [note("食堂安排。" * 300 + "禁止外发", id="b"),
                   note("另一个安排。", id="c", record={"evidence": "仅供本人"}),
                   note("禁止分享前的原稿。", id="d", client="仅供本人")]
        rows = passages.select([*blocked, long, short], "食堂安排", limit=2)
        self.assertEqual([s["id"] for s in rows], [long["id"], short["id"]])
        self.assertEqual(rows[1], dict(short, _start=0, _partial=False))
        self.assertFalse(passages.select([short], "仅供本人"))
        self.assertFalse(passages.select([short], "食堂安排", budget=0))
        self.assertFalse(passages.select([short], "食堂安排", limit=0))

    def test_opposite_ends_of_a_source_just_over_one_window(self):
        before, after = "山景车票已售罄。", "更正，山景车票仍有余票。"
        src = note(before + "清点。" * 164 + after)
        spans = passages.select([src], "山景车票售罄了吗？")
        self.assertTrue(all(any(line in s["body"] for s in spans) for line in (before, after)))
        ordered = sorted(spans, key=lambda s: s["_start"])
        self.assertLessEqual(ordered[0]["_start"] + len(ordered[0]["body"]), ordered[1]["_start"])

    def test_never_combine_distinct_owners_or_dossier_groups(self):
        primary = note("曲目登记。", owner="first")
        for alternate in (note("曲目清单。", owner="second"),
                          note("曲目详单。", owner="first", record=None),
                          note("曲目变更。", owner="first", record=dict(topic="剧场", branch="分部"))):
            self.assertFalse(passages.select([primary, alternate], "曲目"))
        admitted = passages.select([primary, note("曲目。", status="draft"),
                                    note("备用曲目。", scope="shared")], "曲目")
        self.assertEqual(admitted, [dict(primary, _start=0, _partial=False)])
