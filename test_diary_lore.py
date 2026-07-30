import json
import unittest

import diary_lore
from bomb_diary import build_diary_messages


class DiaryLoreTest(unittest.TestCase):
    def _data(self,*texts,**extra):
        timeline=[{"audio":{"asr_text":text}} for text in texts]
        return {"total_events":0,"total_interactions":max(1,len(timeline)),
                "interaction_timeline":timeline or [{}],"users":[],"appearance_changes":[],**extra}

    def test_corpus_has_versioned_substantial_content_and_no_long_source_text(self):
        cards=diary_lore._load_items(diary_lore.LORE_FILE,"cards")
        examples=diary_lore._load_items(diary_lore.EXAMPLES_FILE,"examples")
        self.assertGreaterEqual(len(cards),15);self.assertGreaterEqual(len(examples),12)
        self.assertTrue(all(x.get("forbidden_claims") and x.get("sources") for x in cards))
        self.assertTrue(all(len(fact)<180 for x in cards for fact in x.get("facts") or []))

    def test_character_corpus_is_large_and_alias_retrieval_expands_one_relation(self):
        cards=diary_lore._load_lore_corpus()
        characters=[x for x in cards if x.get("kind")=="character"]
        self.assertGreaterEqual(len(cards),50)
        self.assertGreaterEqual(len(characters),35)
        result=diary_lore.retrieve_diary_knowledge(self._data("妮可今天又在盘算狡兔屋的账。"))
        ids=[x["id"] for x in result["retrieved_lore"]]
        self.assertIn("nicole",ids)
        self.assertTrue(set(ids)&{"anby","billy","nekomata"})
        nicole=next(x for x in result["retrieved_lore"] if x["id"]=="nicole")
        self.assertIn("妮可",nicole["aliases"])
        self.assertNotIn("sources",nicole)

    def test_retrieval_is_bounded_and_strips_sources(self):
        result=diary_lore.retrieve_diary_knowledge(self._data("空洞里迷路了，需要导航和萝卜数据。"))
        self.assertLessEqual(len(result["retrieved_lore"]),5)
        self.assertLessEqual(len(result["retrieved_diary_examples"]),2)
        self.assertTrue(any(x["id"] in {"hollows","carrot_data","proxy_work"} for x in result["retrieved_lore"]))
        self.assertTrue(all("sources" not in x for x in result["retrieved_lore"]))

    def test_contradiction_example_requires_real_positive_and_negative_pair(self):
        single=diary_lore.retrieve_diary_knowledge(self._data("我不喜欢巧克力。"))
        self.assertNotIn("contradiction_suspicion",[x["id"] for x in single["retrieved_diary_examples"]])
        pair=diary_lore.retrieve_diary_knowledge(self._data("我喜欢巧克力。","我不喜欢巧克力。"))
        self.assertIn("contradiction_suspicion",[x["id"] for x in pair["retrieved_diary_examples"]])

    def test_stable_state_only_returns_no_content_example(self):
        data=self._data();data["interaction_timeline"]=[{"vision":{"person_present":True,"eye_contact":True}}]
        result=diary_lore.retrieve_diary_knowledge(data)
        self.assertEqual(result["retrieved_lore"],[])
        self.assertEqual([x["id"] for x in result["retrieved_diary_examples"]],["no_content_guard"])

    def test_touch_example_needs_touch_evidence(self):
        no_touch=diary_lore.retrieve_diary_knowledge(self._data("今天碰见你了。"))
        self.assertNotIn("gentle_touch",[x["id"] for x in no_touch["retrieved_diary_examples"]])
        data=self._data();data["interaction_timeline"]=[{"touch":{"touch_detected":True,"touch_type":"single_tap"}}]
        yes_touch=diary_lore.retrieve_diary_knowledge(data)
        self.assertIn("gentle_touch",[x["id"] for x in yes_touch["retrieved_diary_examples"]])

    def test_local_incremental_gate_skips_stable_state_but_not_real_asr(self):
        stable=self._data();stable["current_diary"]="已有正文"
        self.assertTrue(diary_lore.should_skip_incremental_generation(stable))
        first=self._data();first["current_diary"]=""
        self.assertFalse(diary_lore.should_skip_incremental_generation(first))
        speech=self._data("我今天很难过。");speech["current_diary"]="已有正文"
        self.assertFalse(diary_lore.should_skip_incremental_generation(speech))

    def test_examples_encode_biased_mischievous_eous_not_generic_comfort(self):
        examples={x["id"]:x for x in diary_lore._load_items(diary_lore.EXAMPLES_FILE,"examples")}
        self.assertIn("临时提高一点待遇",examples["praise_smug"]["example"])
        self.assertIn("故意慢半拍",examples["ignored_unresolved"]["example"])
        self.assertIn("我今天就是偏心",examples["user_sad_companion"]["example"])
        self.assertNotIn("一切都会好",examples["user_sad_companion"]["example"])

    def test_prompt_marks_lore_and_examples_as_non_factual(self):
        data=self._data("我今天很难过。")
        data.update(diary_lore.retrieve_diary_knowledge(data))
        messages=build_diary_messages("2026-07-28",data)
        system=messages[0]["content"];body=messages[1]["content"]
        self.assertIn("知识卡不是今天的事实",system)
        self.assertIn("只学习情绪推进",system)
        self.assertIn('"retrieved_lore"',body)
        self.assertIn('"retrieved_diary_examples"',body)
        self.assertNotIn("hoyolab.com",body)


if __name__=="__main__":unittest.main()
