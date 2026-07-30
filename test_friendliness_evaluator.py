import json
import os
import tempfile
import time
import unittest

from friendliness_evaluator import (
    EvaluationResult,
    FriendlinessAPIConfig,
    FriendlinessEvaluationManager,
    InteractionSegment,
    evaluate_segment,
)
from user_library import UserLibrary


class FakeResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"message": {"content": self.content}}]}


class FakeHTTP:
    def __init__(self, content):
        self.content = content
        self.calls = []

    def post(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return FakeResponse(self.content)


class FriendlinessEvaluatorTests(unittest.TestCase):
    def test_api_output_is_validated_and_mapped(self):
        segment = InteractionSegment("i1", "u1", 1, 2, ["谢谢你"], ["intent:praise"], [])
        http = FakeHTTP(json.dumps({
            "direction": "positive", "intensity": "moderate",
            "confidence": 0.9, "reason": "明确感谢伊埃斯",
        }))
        delta, confidence, reason = evaluate_segment(
            segment, FriendlinessAPIConfig("https://example.test/v1", "key"), http)
        self.assertEqual(delta, 0.15)
        self.assertEqual(confidence, 0.9)
        self.assertIn("感谢", reason)
        self.assertEqual(len(http.calls), 1)
        self.assertFalse(http.calls[0][1]["json"]["enable_thinking"])
        self.assertEqual(http.calls[0][1]["json"]["response_format"], {"type": "json_object"})
        content = http.calls[0][1]["json"]["messages"][1]["content"]
        self.assertIsInstance(content, str)

    def test_manager_uses_llm_once_after_debounce(self):
        def evaluator(segment, _config):
            return 0.3, 0.9, "明确友好"

        manager = FriendlinessEvaluationManager(
            config=object(), debounce_seconds=0, evaluator=evaluator)
        manager.observe("u1", ["intent:praise"], {"asr_text": "你真棒"}, {}, {}, {}, now=1)
        deadline = time.time() + 2
        results = []
        while time.time() < deadline and not results:
            results = manager.drain_results()
            time.sleep(0.01)
        manager.close()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].source, "llm")
        self.assertEqual(results[0].delta, 0.3)

    def test_failure_returns_rule_fallback(self):
        def evaluator(_segment, _config):
            raise TimeoutError("slow")

        manager = FriendlinessEvaluationManager(
            config=object(), debounce_seconds=0, evaluator=evaluator)
        manager.observe("u1", ["gesture:thumbs_up"], {}, {}, {}, {}, now=1)
        deadline = time.time() + 2
        results = []
        while time.time() < deadline and not results:
            results = manager.drain_results()
            time.sleep(0.01)
        manager.close()
        self.assertEqual(results[0].source, "rule_fallback")
        self.assertEqual(results[0].rule_events, ("gesture:thumbs_up",))

    def test_library_llm_update_is_deduplicated_and_rule_compatible(self):
        with tempfile.TemporaryDirectory() as directory:
            library = UserLibrary(
                enabled=True,
                index_path=os.path.join(directory, "index.json"),
                photos_dir=os.path.join(directory, "photos"),
            )
            uid = library.enroll([1.0, 0.0], None, now=1)
            self.assertTrue(library.apply_friendliness_evaluation(
                uid, "interaction-1", 0.15, 0.9, "友好"))
            self.assertFalse(library.apply_friendliness_evaluation(
                uid, "interaction-1", 0.15, 0.9, "重复"))
            self.assertAlmostEqual(library.users[uid]["friendliness_score"], 3.15)
            library.apply_friendliness_event(uid, "gesture:thumbs_up")
            self.assertGreater(library.users[uid]["friendliness_score"], 3.15)

    def test_stats_distinguish_llm_hit_from_rule_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            library = UserLibrary(
                enabled=True,
                index_path=os.path.join(directory, "index.json"),
                photos_dir=os.path.join(directory, "photos"),
            )
            uid = library.enroll([1.0, 0.0], None, now=1)
            library.apply_friendliness_evaluation(uid, "llm-change", -0.15, 0.9, "负面")
            library.apply_friendliness_evaluation(uid, "llm-none", 0.0, 0.9, "中立")
            library.apply_friendliness_rule_fallback(
                uid, "fallback", ["intent:teasing"], "超时")
            stats = library.friendliness_evaluation_stats(uid)
            self.assertEqual(stats["llm_processed"], 2)
            self.assertEqual(stats["llm_changed"], 1)
            self.assertEqual(stats["llm_hit_rate"], 0.5)
            self.assertEqual(stats["all_processed"], 3)
            self.assertEqual(stats["rule_fallback"], 1)
            self.assertAlmostEqual(stats["rule_fallback_rate"], 1 / 3)
            fallback = library.users[uid]["friendliness_evaluations"][-1]
            self.assertEqual(fallback["source"], "rule_fallback")
            self.assertEqual(fallback["rule_events"], ["intent:teasing"])


if __name__ == "__main__":
    unittest.main()
