import os,tempfile,unittest
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo
from bomb_diary import *
class Users:
 def __init__(self):self.users={"u":{"slot":1,"friendliness_score":4.2}};self.calls=[]
 def display_label(self,u):return "known01"
 def familiarity_coefficient(self,u):self.calls.append(u);return 1.2
class Response:
 status_code=200
 def json(self):return {"choices":[{"message":{"content":"# 标题\n\n正文"}}]}
class Http:
 def __init__(self,response=Response(),error=None):self.response=response;self.error=error;self.kw=None
 def post(self,*a,**kw):self.kw=kw; (_ for _ in ()).throw(self.error) if self.error else None; return self.response
class Tests(unittest.TestCase):
 def setUp(self):self.t=tempfile.TemporaryDirectory();self.base=Path(self.t.name);self.s=DiaryEventStore(self.base,ZoneInfo("Asia/Shanghai"))
 def tearDown(self):self.t.cleanup()
 def test_store_aggregate_prompt(self):
  x=self.s.append_event("u","intent:praise",{"E":101,"U":-1,"I":50},1784887200.25);self.assertEqual(x["eui"]["E"],100)
  users=Users();data=collect_daily_data("2026-07-24",self.s,users);self.assertEqual(data["total_events"],1);self.assertEqual(users.calls,["u"])
  msg=build_diary_messages("2026-07-24",data);self.assertIn("不得编造用户原话",msg[0]["content"]);self.assertNotIn('"u"',msg[1]["content"])
 def test_interaction_snapshot_contains_full_context(self):
  self.s.append_interaction(
   {"person_present":True,"face_emotion":"happy","distance_level":"near"},
   {"speech_detected":True,"asr_text":"今天聊得很开心","semantic_intent":"chat"},
   {"touch_detected":True,"touch_type":"single_tap"},{"is_triggered":False},
   {"body_posture":"upright","physical_state":"idle"},
   {"M":"M2","m_reason":"speech","E":45,"U":12,"I":61,
    "fired_stimuli":["intent:chat"],"eui_reasons_by_dimension":{"I":{"ambient":["scene cue"]}}},
   user={"user_id":"u","display_label":"known01"},timestamp=1784887200.25)
  rows,skipped=self.s.read_interactions("2026-07-24")
  self.assertEqual(skipped,0);self.assertEqual(rows[0]["audio"]["asr_text"],"今天聊得很开心")
  self.assertEqual(rows[0]["decision"]["M"],"M2")
  data=collect_daily_data("2026-07-24",self.s,Users())
  self.assertEqual(data["total_interactions"],1);self.assertEqual(data["interaction_timeline"][0]["touch"]["touch_type"],"single_tap")

 def test_previous_diaries_only_before_target_date(self):
  entries=self.base/"entries";entries.mkdir()
  (entries/"2026-07-22.md").write_text("前天借出一本书",encoding="utf-8")
  (entries/"2026-07-24.md").write_text("今天早上已经写过的内容",encoding="utf-8")
  (entries/"2026-07-25.md").write_text("未来内容",encoding="utf-8")
  self.s.append_interaction({}, {"asr_text":"今天来还书"}, {}, {}, {}, {"M":"M2"}, timestamp=1784887200.25)
  data=collect_daily_data("2026-07-24",self.s,Users())
  self.assertEqual([x["date"] for x in data["previous_diaries"]],["2026-07-22"])
  self.assertIn("今天早上已经写过的内容",data["current_diary"])
  self.assertIn("前天借出一本书",build_diary_messages("2026-07-24",data)[1]["content"])

 def test_invalid_and_bad_line(self):
  with self.assertRaises(DiaryValidationError):self.s.append_event("u","",{"E":1,"U":2,"I":3})
  p=self.base/"events"/"2026-07-24.jsonl";p.parent.mkdir();p.write_text("bad\n");self.assertEqual(self.s.read_events("2026-07-24"),[]);self.assertEqual(self.s.last_skipped_lines,1)
 def test_http_config_save(self):
  with mock.patch.dict(os.environ,{},clear=True):
   with self.assertRaises(DiaryConfigError):DiaryConfig.from_env()
  c=DiaryConfig("https://x/v1","secret","Qwen/32B");h=Http();self.assertTrue(generate_diary([],c,h).startswith("#"));self.assertEqual(h.kw["timeout"],(5,300))
  class Bad(Response):status_code=401
  with self.assertRaises(DiaryGenerationError):generate_diary([],c,Http(Bad()))
  class Imperfect(Response):
   def json(self):return {"choices":[{"message":{"content":"## 小记\n\n他今天来啦"}}]}
  self.assertIn("他今天来啦",generate_diary([],c,Http(Imperfect())))
  target=save_diary("2026-07-24","# 一",self.base)
  save_diary("2026-07-24","# 二",self.base)
  self.assertIn("# 一",target.read_text());self.assertIn("# 二",target.read_text());self.assertIn("又想起一点",target.read_text())
  save_diary("2026-07-24","# 二",self.base,True);self.assertIn("# 二",target.read_text())
if __name__=="__main__":unittest.main()
