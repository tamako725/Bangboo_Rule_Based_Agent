"""长期用户画像的本地测试；不访问真实大模型或网络。"""
import json
from pathlib import Path
import tempfile
import unittest

import user_library
import user_profile


def fact(evidence, timestamp=100.0, category="preference", predicate="喜欢"):
    return {"category": category, "predicate": predicate, "object": "红茶",
            "evidence": evidence, "source_timestamp": timestamp, "source_date": "2026-07-27",
            "confidence": 0.95, "sensitivity": "personal", "diary_usage": "allowed"}


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return {"choices": [{"message": {"content": json.dumps(self.payload,
                                                                 ensure_ascii=False)}}]}


class FakeHTTP:
    def __init__(self, payload):
        self.payload = payload
        self.kwargs = []

    def post(self, *args, **kwargs):
        self.kwargs.append(kwargs)
        return FakeResponse(self.payload)


class UserProfileTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.lib = user_library.UserLibrary(
            index_path=str(root / "index.json"), photos_dir=str(root / "photos"),
            appearances_dir=str(root / "appearances"), profiles_dir=str(root / "profiles"),
            enabled=True)
        self.lib.users["user_demo"] = {"slot": 1, "embeddings": []}
        self.store = user_profile.UserProfileStore(root / "profiles")

    def tearDown(self):
        self.temp.cleanup()

    def test_fact_is_idempotent_and_materialized(self):
        fact_id, added = self.store.append_fact("user_demo", fact("我喜欢红茶"))
        same_id, added_again = self.store.append_fact("user_demo", fact("我喜欢红茶"))
        self.assertTrue(added)
        self.assertFalse(added_again)
        self.assertEqual(fact_id, same_id)
        profile = json.loads((self.store.user_dir("user_demo") /
                              "current_profile.json").read_text(encoding="utf-8"))
        self.assertEqual(profile["fact_count"], 1)
        self.assertEqual(profile["schema_version"], 2)
        self.assertEqual(profile["categories"], {"preference": ["红茶"]})
        self.assertNotIn("evidence", json.dumps(profile, ensure_ascii=False))

    def test_compact_view_keeps_meaningful_predicate_and_deduplicates(self):
        first=fact("小雨是我女朋友",category="relationship",predicate="当前女朋友")
        first["object"]="小雨";self.store.append_fact("user_demo",first)
        duplicate=fact("小雨确实是我女朋友",timestamp=101,category="relationship",predicate="当前女朋友")
        duplicate["object"]="小雨";self.store.append_fact("user_demo",duplicate)
        profile=self.store.materialize("user_demo")
        self.assertEqual(profile["fact_count"],2)
        self.assertEqual(profile["categories"]["relationship"],["当前女朋友：小雨"])
        self.assertEqual(len(self.store.active_facts("user_demo")),2)

    def test_supersede_and_sensitive_retrieval(self):
        old_id, _ = self.store.append_fact(
            "user_demo", fact("小雨是我女朋友", category="relationship",
                              predicate="当前女朋友"))
        self.store.supersede("user_demo", [old_id], "我们分手了", 200)
        new = fact("我现在的女朋友是小安", timestamp=201, category="relationship",
                   predicate="当前女朋友")
        new.update(object="小安", sensitivity="sensitive", diary_usage="when_relevant")
        self.store.append_fact("user_demo", new)
        self.assertEqual(len(self.store.active_facts("user_demo")), 1)
        self.assertEqual(self.store.relevant_memories("user_demo", "今天天气不错"), [])
        self.assertEqual(len(self.store.relevant_memories("user_demo", "聊到女朋友了")), 1)

    def test_extraction_rejects_hallucination_and_blocked_category(self):
        data = {"date": "2026-07-27", "_profile_source_interactions": [
            {"timestamp": 100.0, "user": {"user_id": "user_demo"},
             "audio": {"asr_text": "我喜欢红茶，我女朋友叫小安"}}]}
        payload = {"facts": [
            {"category": "preference", "predicate": "喜欢", "object": "红茶",
             "evidence": "我喜欢红茶", "confidence": .96, "sensitivity": "personal",
             "diary_usage": "allowed", "temporal_status": "current",
             "supersedes_fact_ids": []},
            {"category": "health", "predicate": "患有", "object": "过敏",
             "evidence": "我喜欢红茶", "confidence": .99},
            {"category": "preference", "predicate": "喜欢", "object": "咖啡",
             "evidence": "我喜欢咖啡", "confidence": .99},
            {"category": "relationship", "predicate": "当前女朋友", "object": "小安",
             "evidence": "我女朋友叫小安", "confidence": .95,
             "sensitivity": "normal", "diary_usage": "allowed",
             "supersedes_fact_ids": []}], "candidates": []}
        config = user_profile.ProfileExtractionConfig("https://example.test/v1", "key", "model")
        http = FakeHTTP(payload)
        result = user_profile.update_profiles_from_daily_data(
            data, self.lib, self.store, config, http)
        prompt = http.kwargs[0]["json"]["messages"][0]["content"]
        self.assertIn("自动语音识别", prompt)
        self.assertIn("‘不帮助’可能是‘邦布’", prompt)
        self.assertIn("证据evidence必须逐字来自某条utterance", prompt)
        self.assertEqual(result["facts_added"], 2)
        facts = self.store.active_facts("user_demo")
        relationship = next(x for x in facts if x["category"] == "relationship")
        self.assertEqual(relationship["sensitivity"], "sensitive")
        self.assertEqual(relationship["diary_usage"], "when_relevant")
        retry = user_profile.update_profiles_from_daily_data(
            data, self.lib, self.store, config, FakeHTTP(payload))
        self.assertEqual(retry["facts_added"], 0)

    def test_remove_user_also_removes_profile(self):
        self.store.append_fact("user_demo", fact("我喜欢红茶"))
        self.lib._save()
        self.assertTrue(self.lib.remove_user("user_demo"))
        self.assertFalse(self.store.user_dir("user_demo").exists())

    def test_asr_without_user_uses_single_nearby_confirmed_identity(self):
        data = {"date": "2026-07-27", "_profile_source_interactions": [
            {"timestamp": 98.0, "user": {"user_id": "user_demo"}, "audio": {}},
            {"timestamp": 100.0, "user": None, "audio": {"asr_text": "我喜欢巧克力"}}]}
        payload = {"facts": [{"category": "preference", "predicate": "喜欢",
            "object": "巧克力", "evidence": "我喜欢巧克力", "confidence": .98,
            "sensitivity": "personal", "diary_usage": "allowed",
            "supersedes_fact_ids": []}], "candidates": []}
        config = user_profile.ProfileExtractionConfig("https://example.test/v1", "key", "model")
        result = user_profile.update_profiles_from_daily_data(
            data, self.lib, self.store, config, FakeHTTP(payload))
        self.assertEqual(result["facts_added"], 1)

    def test_negated_plan_cannot_be_added_as_positive_plan(self):
        data={"date":"2026-07-28","_profile_source_interactions":[
            {"timestamp":200.0,"user":{"user_id":"user_demo"},"audio":{"asr_text":"不去爬山"}}]}
        payload={"facts":[{"category":"plan","predicate":"plans_to","object":"去爬山",
            "evidence":"不去爬山","confidence":.99,"sensitivity":"personal","diary_usage":"allowed"}],
            "candidates":[{"category":"plan","description":"取消爬山","evidence":"不去爬山","confidence":.99}]}
        config=user_profile.ProfileExtractionConfig("https://example.test/v1","key","model")
        result=user_profile.update_profiles_from_daily_data(data,self.lib,self.store,config,FakeHTTP(payload))
        self.assertEqual(result["facts_added"],0);self.assertEqual(len(self.store.active_facts("user_demo")),0)

    def test_active_fact_object_cannot_be_copied_into_unrelated_evidence(self):
        existing=fact("我不喜欢白色衣服",category="dislike",predicate="dislikes");existing["object"]="白色衣服"
        self.store.append_fact("user_demo",existing)
        data={"date":"2026-07-28","_profile_source_interactions":[
            {"timestamp":200.0,"user":{"user_id":"user_demo"},"audio":{"asr_text":"我不喜欢蓝色衣服"}}]}
        payload={"facts":[
            {"category":"dislike","predicate":"dislikes","object":"白色衣服","evidence":"我不喜欢蓝色衣服","confidence":.99,"sensitivity":"personal","diary_usage":"allowed"},
            {"category":"dislike","predicate":"dislikes","object":"蓝色衣服","evidence":"我不喜欢蓝色衣服","confidence":.99,"sensitivity":"personal","diary_usage":"allowed"}],"candidates":[]}
        config=user_profile.ProfileExtractionConfig("https://example.test/v1","key","model")
        result=user_profile.update_profiles_from_daily_data(data,self.lib,self.store,config,FakeHTTP(payload))
        self.assertEqual(result["facts_added"],1)
        objects=[x["object"] for x in self.store.active_facts("user_demo")]
        self.assertEqual(objects.count("白色衣服"),1);self.assertIn("蓝色衣服",objects)

    def test_malformed_response_is_retried_once(self):
        data={"date":"2026-07-27","_profile_source_interactions":[
            {"timestamp":100.0,"user":{"user_id":"user_demo"},"audio":{"asr_text":"我喜欢红茶"}}]}
        good={"facts":[{"category":"preference","predicate":"喜欢","object":"红茶",
            "evidence":"我喜欢红茶","confidence":.98,"sensitivity":"personal",
            "diary_usage":"allowed","supersedes_fact_ids":[]}],"candidates":[]}
        class SequenceHTTP:
            def __init__(self):self.calls=0
            def post(self,*args,**kwargs):
                self.calls+=1
                if self.calls==1:
                    class Bad:
                        status_code=200
                        def json(self):return {"choices":[{"message":{"content":"```json\n{bad"}}]}
                    return Bad()
                return FakeResponse(good)
        http=SequenceHTTP();config=user_profile.ProfileExtractionConfig("https://example.test/v1","key","model")
        result=user_profile.update_profiles_from_daily_data(data,self.lib,self.store,config,http)
        self.assertEqual(http.calls,2);self.assertEqual(result["facts_added"],1)

    def test_explicit_self_report_cannot_silently_produce_empty_profile(self):
        data = {"date": "2026-07-27", "_profile_source_interactions": [
            {"timestamp": 100.0, "user": {"user_id": "user_demo"},
             "audio": {"asr_text": "我喜欢巧克力"}}]}
        config = user_profile.ProfileExtractionConfig("https://example.test/v1", "key", "model")
        with self.assertRaisesRegex(RuntimeError, "明确用户自述"):
            user_profile.update_profiles_from_daily_data(
                data, self.lib, self.store, config,
                FakeHTTP({"facts": [], "candidates": []}))


if __name__ == "__main__":
    unittest.main()
