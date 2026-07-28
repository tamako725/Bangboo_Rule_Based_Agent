import tempfile,unittest
from pathlib import Path
from zoneinfo import ZoneInfo
from bomb_diary import DiaryEventStore
import profile_updater,user_library,user_profile
from test_user_profile import FakeHTTP

class ProfileUpdaterTest(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();root=Path(self.temp.name)
  self.store=DiaryEventStore(root/"diary",ZoneInfo("Asia/Shanghai"))
  self.lib=user_library.UserLibrary(index_path=str(root/"index.json"),photos_dir=str(root/"photos"),appearances_dir=str(root/"appearances"),profiles_dir=str(root/"profiles"),enabled=True)
  self.lib.users["user_demo"]={"slot":1,"embeddings":[]}
  self.config=user_profile.ProfileExtractionConfig("https://example.test/v1","key","model")
 def tearDown(self):self.temp.cleanup()
 def test_independent_cursor_retry_and_idempotency(self):
  stamp=100.0;self.store.append_interaction({}, {"asr_text":"我喜欢红茶"}, {}, {}, {}, {"M":"M2"},user={"user_id":"user_demo"},timestamp=stamp)
  empty=FakeHTTP({"facts":[],"candidates":[]})
  with self.assertRaisesRegex(RuntimeError,"明确用户自述"):
   profile_updater.update_date("1970-01-01",self.store,self.lib,self.config,empty,force=True)
  self.assertIsNone(profile_updater.profile_source_cursor(self.store.base_dir,"1970-01-01"))
  payload={"facts":[{"category":"preference","predicate":"喜欢","object":"红茶","evidence":"我喜欢红茶","confidence":.98,"sensitivity":"personal","diary_usage":"allowed","supersedes_fact_ids":[]}],"candidates":[]}
  result=profile_updater.update_date("1970-01-01",self.store,self.lib,self.config,FakeHTTP(payload),force=True)
  self.assertEqual(result["facts_added"],1);self.assertEqual(profile_updater.profile_source_cursor(self.store.base_dir,"1970-01-01"),stamp)
  self.assertEqual(profile_updater.update_date("1970-01-01",self.store,self.lib,self.config,FakeHTTP(payload),force=True)["status"],"up_to_date")
 def test_new_asr_is_processed_immediately_without_idle_wait(self):
  stamp=100.0;self.store.append_interaction({}, {"asr_text":"我喜欢红茶"}, {}, {}, {}, {"M":"M2"},user={"user_id":"user_demo"},timestamp=stamp)
  payload={"facts":[{"category":"preference","predicate":"喜欢","object":"红茶","evidence":"我喜欢红茶","confidence":.98,"sensitivity":"personal","diary_usage":"allowed","supersedes_fact_ids":[]}],"candidates":[]}
  result=profile_updater.update_date("1970-01-01",self.store,self.lib,self.config,FakeHTTP(payload),force=False,now=stamp)
  self.assertEqual(result["facts_added"],1);self.assertEqual(profile_updater.profile_source_cursor(self.store.base_dir,"1970-01-01"),stamp)
 def test_carried_asr_after_cursor_is_not_reextracted(self):
  self.store.append_interaction({}, {"asr_text":"我喜欢红茶"}, {}, {}, {}, {"M":"M2"},user={"user_id":"user_demo"},timestamp=100)
  profile_updater._write_state(self.store.base_dir,{"schema_version":1,"cursors":{"1970-01-01":100}})
  self.store.append_interaction({}, {"asr_text":"我喜欢红茶"}, {}, {}, {}, {"M":"M2"},user={"user_id":"user_demo"},timestamp=110)
  result=profile_updater.update_date("1970-01-01",self.store,self.lib,self.config,force=True)
  self.assertEqual(result["status"],"no_asr");self.assertEqual(profile_updater.profile_source_cursor(self.store.base_dir,"1970-01-01"),110)
 def test_no_asr_advances_without_model(self):
  self.store.append_interaction({}, {}, {}, {}, {}, {"M":"M2"},timestamp=100)
  result=profile_updater.update_date("1970-01-01",self.store,self.lib,self.config,force=True)
  self.assertEqual(result["status"],"no_asr");self.assertEqual(profile_updater.profile_source_cursor(self.store.base_dir,"1970-01-01"),100)
if __name__=="__main__":unittest.main()
