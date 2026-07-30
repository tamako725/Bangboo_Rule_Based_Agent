import os,tempfile,unittest
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo
from bomb_diary import *
from bomb_diary import _diary_repeats_current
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
  data["appearance_changes"]=[{"display_label":"known01","changes":[{"category":"hair_accessory","description":"比上次多了一枚黄色发卡","confidence":0.93,"evidence":["face_detail"]}]}]
  msg=build_diary_messages("2026-07-24",data);system=msg[0]["content"]
  self.assertIn("不得编造用户原话",system);self.assertIn("只有该列表明确给出的变化",system)
  self.assertIn("只选择最能点燃伊埃斯好奇心",system);self.assertIn("问候、普通寒暄",system)
  self.assertIn("共情不是思考的终点",system);self.assertIn("伊埃斯自己的思考应占主要篇幅",system)
  self.assertIn("作为伊埃斯继续联想的跳板",system);self.assertIn("而不只是点缀一个专有名词",system)
  self.assertIn("不要为了例行介绍而重复外观档案",system)
  self.assertIn("不是只会忠诚响应的工具",system);self.assertIn("无伤大雅的",system)
  self.assertIn("不要强行正能量",system);self.assertIn("不必保持客观中立",system)
  self.assertIn("善意是偏心后的选择",system);self.assertIn("不负责公平",system)
  self.assertIn("不会伤人的小报复",system);self.assertIn("而不只是加一个‘哼’",system)
  self.assertIn("核心震动/波动",system);self.assertIn("值得继续追踪",system);self.assertIn("报告式套话",system)
  self.assertIn("动笔前在内部依次完成四步",system);self.assertIn("共情不是思考的终点",system)
  self.assertIn("不能从一句话推导用户",system)
  self.assertIn("自动语音识别原始结果",system);self.assertIn("‘不帮助’可能是‘邦布’",system)
  self.assertIn("不能把猜测后的文本写成用户原话或确定事实",system)
  self.assertIn("黄色发卡",msg[1]["content"]);self.assertNotIn('"u"',msg[1]["content"])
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
  prompt=build_diary_messages("2026-07-24",data)[1]["content"]
  self.assertIn("前天借出一本书",prompt)
  self.assertNotIn("今天早上已经写过的内容",prompt)
  self.assertIn('"current_diary_already_exists":true',prompt)

 def test_incremental_cursor_and_delete_consumed_logs(self):
  first=1784887200.0;second=first+60
  self.s.append_event("u","intent:praise",{"E":1,"U":2,"I":3},first)
  self.s.append_interaction({}, {}, {}, {}, {}, {"M":"M2"},timestamp=first)
  # 模拟模型生成期间又到达一轮新交互；本次保存的source_until只到first。
  self.s.append_event("u","touch",{"E":4,"U":5,"I":6},second)
  self.s.append_interaction({}, {"asr_text":"第二次互动"}, {}, {}, {}, {"M":"M2"},timestamp=second)
  save_diary("2026-07-24","# 第一次",self.base,source_until=first)
  deleted=self.s.delete_consumed_through("2026-07-24",first)
  self.assertEqual(deleted,(1,1))
  remaining_events=self.s.read_events("2026-07-24")
  remaining_interactions,_=self.s.read_interactions("2026-07-24")
  self.assertEqual([x["timestamp"] for x in remaining_events],[second])
  self.assertEqual([x["timestamp"] for x in remaining_interactions],[second])
  data=collect_daily_data("2026-07-24",self.s,Users())
  self.assertEqual((data["total_events"],data["total_interactions"]),(1,1))
  self.assertEqual(data["source_cursor"],first)
  save_diary("2026-07-24","# 第二次",self.base,source_until=second)
  self.assertEqual(self.s.delete_consumed_through("2026-07-24",second),(1,1))
  self.assertFalse((self.base/"events"/"2026-07-24.jsonl").exists())
  self.assertFalse((self.base/"interactions"/"2026-07-24.jsonl").exists())

 def test_repeated_current_diary_is_hard_failure(self):
  repeated="## 旧内容\n\n"+("known01今天来互动，这一段已经写进当天日记。"*8)
  c=DiaryConfig("https://x/v1","secret","Qwen/32B")
  # 使用与current_diary完全相同的返回内容，验证两次重试后拒绝保存。
  class Repeated(Response):
   def json(self):return {"choices":[{"message":{"content":repeated}}]}
  with self.assertRaises(DiaryGenerationError):
   generate_diary([],c,Http(Repeated()),current_diary=repeated)
  # 实测第三稿不是逐字复制，而是保留同一批人物特征、眼镜变化、用户问句和触摸事实
  # 重新措辞；三元组覆盖率也必须把这种“换词复述”识别为重复。
  old=("known01今天第二次出现在镜头前，先前还能看到眼镜，这次没有再出现在画面里。"
       "发绺和白色耳机还是熟悉的样子。那个人问：我换了一件衣服，你可以认出来吗？"
       "衣服变化还没有可靠结果，不能乱猜。那个人靠近时轻触我的身体，这份日常问候值得记住。")
  paraphrase=("known01今天第二次出现时，眼镜不见了，但白色耳机和发绺依旧熟悉。"
              "那个人问我换了一件衣服，你可以认出来吗？衣服变化还没能可靠解析。"
              "靠近时又轻触我的身体，这份触碰和问候像是可靠的日常委托。")
  self.assertTrue(_diary_repeats_current(paraphrase,old))

 def test_consumed_asr_carried_into_new_snapshot_is_removed(self):
  first=1784887200.0;second=first+60
  save_diary("2026-07-24","## 第一段\n\n用户说：今天聊得很开心",self.base,source_until=first)
  self.s.append_interaction({}, {"asr_text":"今天聊得很开心"}, {}, {}, {}, {"M":"M2"},timestamp=second)
  data=collect_daily_data("2026-07-24",self.s,Users())
  self.assertEqual(data["total_interactions"],1)
  self.assertNotIn("今天聊得很开心",json.dumps(data["interaction_timeline"],ensure_ascii=False))

 def test_incremental_prompt_strips_stable_history_and_accepts_no_content(self):
  self.s.append_event("u","presence",{"E":1,"U":2,"I":3},1784887200.25)
  self.s.append_interaction({}, {}, {}, {}, {}, {"M":"M2"},timestamp=1784887200.25)
  data=collect_daily_data("2026-07-24",self.s,Users());data["current_diary"]="旧正文"
  data["previous_diaries"]=[{"date":"2026-07-23","content":"旧事"}]
  data["users"][0]["appearance_description"]="戴眼镜、留发绺"
  messages=build_diary_messages("2026-07-24",data)
  body=messages[1]["content"]
  self.assertNotIn("戴眼镜",body);self.assertIn("旧事",body)
  class Empty(Response):
   def json(self):return {"choices":[{"message":{"content":"NO_APPENDABLE_CONTENT"}}]}
  self.assertIsNone(generate_diary(messages,DiaryConfig("https://x/v1","secret","Qwen/32B"),Http(Empty()),current_diary="旧正文"))
  save_diary("2026-07-24","## 旧片段",self.base,source_until=1)
  advance_diary_cursor("2026-07-24",2,self.base)
  self.assertEqual(diary_source_cursor(self.base/"entries"/"2026-07-24.md"),2)

 def test_invalid_and_bad_line(self):
  with self.assertRaises(DiaryValidationError):self.s.append_event("u","",{"E":1,"U":2,"I":3})
  p=self.base/"events"/"2026-07-24.jsonl";p.parent.mkdir();p.write_text("bad\n");self.assertEqual(self.s.read_events("2026-07-24"),[]);self.assertEqual(self.s.last_skipped_lines,1)
 def test_http_config_save(self):
  missing_config=self.base/"missing.json"
  with mock.patch.dict(os.environ,{"BOMBU_LLM_CONFIG_PATH":str(missing_config)},clear=True):
   with self.assertRaises(DiaryConfigError):DiaryConfig.from_env()
  key_path=self.base/"key.txt";key_path.write_text("local-secret\n")
  config_path=self.base/"llm.json";config_path.write_text(json.dumps({"base_url":"https://local/v1","model":"Qwen/Qwen2.5-72B-Instruct","api_key_file":"key.txt"}))
  with mock.patch.dict(os.environ,{"BOMBU_LLM_CONFIG_PATH":str(config_path)},clear=True):
   local=DiaryConfig.from_env();self.assertEqual((local.base_url,local.api_key,local.model),("https://local/v1","local-secret","Qwen/Qwen2.5-72B-Instruct"))
  with mock.patch.dict(os.environ,{"BOMBU_LLM_CONFIG_PATH":str(config_path),"BOMBU_LLM_MODEL":"Qwen/Qwen3-32B"},clear=True):
   with self.assertRaises(DiaryConfigError):DiaryConfig.from_env()
  with mock.patch.dict(os.environ,{"BOMBU_LLM_CONFIG_PATH":str(config_path),"BOMBU_LLM_MODEL":"Qwen/Qwen2.5-72B-Instruct"},clear=True):
   self.assertEqual(DiaryConfig.from_env().model,"Qwen/Qwen2.5-72B-Instruct")
  c=DiaryConfig("https://x/v1","secret","Qwen/32B");h=Http();self.assertTrue(generate_diary([],c,h).startswith("#"));self.assertEqual(h.kw["timeout"],(5,300))
  class Bad(Response):status_code=401
  with self.assertRaises(DiaryGenerationError):generate_diary([],c,Http(Bad()))
  class Imperfect(Response):
   def json(self):return {"choices":[{"message":{"content":"## 小记\n\n他今天来啦"}}]}
  with self.assertRaises(DiaryGenerationError):
   generate_diary([],c,Http(Imperfect()))
  target=save_diary("2026-07-24","# 一",self.base)
  save_diary("2026-07-24","# 二",self.base)
  self.assertIn("# 一",target.read_text());self.assertIn("# 二",target.read_text());self.assertIn("又想起一点",target.read_text())
  save_diary("2026-07-24","# 二",self.base,True);self.assertIn("# 二",target.read_text())
if __name__=="__main__":unittest.main()
