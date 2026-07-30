"""B.14会面外观记忆回归测试：不需要摄像头或真实网络模型。"""
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

import appearance_memory as am
import user_library


class FakeResponse:
    status_code=200
    def __init__(self,payload): self.payload=payload
    def json(self): return {"choices":[{"message":{"content":json.dumps(self.payload,ensure_ascii=False)}}]}


class FakeHttp:
    def __init__(self,payload): self.payload=payload; self.calls=[]
    def post(self,*args,**kwargs): self.calls.append((args,kwargs)); return FakeResponse(self.payload)


class FakeUsers:
    def __init__(self,root):
        self.enabled=True; self._appearances_dir=str(root); self.users={"u1":{}}
    def display_label(self,user_id): return "known01"


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
        # 棋盘纹理保证Laplacian清晰度非零，避免测试依赖摄像头内容。
        grid=np.indices((240,160)).sum(axis=0)%2
        self.frame=np.repeat((grid*255).astype(np.uint8)[:,:,None],3,axis=2)
        self.face=self.frame[20:100,40:120].copy()
        self.t1=datetime(2026,7,26,10,tzinfo=timezone.utc).timestamp()
        self.t2=datetime(2026,7,27,10,tzinfo=timezone.utc).timestamp()

    def tearDown(self): self.temp.cleanup()

    def test_visual_model_can_be_separate_from_text_72b(self):
        key=self.root/"key.txt";key.write_text("secret",encoding="utf-8")
        config_path=self.root/"llm.json"
        config_path.write_text(json.dumps({
            "base_url":"https://example.test/v1",
            "model":"Qwen/Qwen2.5-72B-Instruct",
            "appearance_model":"Qwen/Qwen3-VL-32B-Instruct",
            "api_key_file":"key.txt",
        }),encoding="utf-8")
        with mock.patch.dict(os.environ,{"BOMBU_LLM_CONFIG_PATH":str(config_path)},clear=True):
            config=am.AppearanceVLMConfig.from_env()
        self.assertEqual(config.model,"Qwen/Qwen3-VL-32B-Instruct")
        self.assertEqual(config.base_url,"https://example.test/v1")

    def _encounter(self,manager,user_id,stamp):
        manager.update(user_id,True,self.frame,(10,10,150,230),self.face,stamp)
        folder=manager.folder; manager.close(stamp+5); return folder

    def test_sessions_best_images_and_pending_gate(self):
        store=am.AppearanceStore(self.root,enabled=True); manager=am.AppearanceSessionManager(store)
        first=self._encounter(manager,"u1",self.t1)
        manifest=store.load_manifest(first)
        self.assertEqual(manifest["status"],"complete")
        self.assertTrue((first/"face_detail.jpg").exists())
        self.assertTrue((first/"body.jpg").exists())

        # identity_confirmed=False模拟FaceIdentifier正在确认换人，不能创建/污染任何会面。
        manager.update("u1",False,self.frame,(10,10,150,230),self.face,self.t2)
        self.assertIsNone(manager.folder)
        second=self._encounter(manager,"u1",self.t2)
        self.assertNotEqual(first,second)
        self.assertEqual(len(store.list_encounters("u1")),2)

    def test_vlm_sanitization_cache_and_sensitive_filter(self):
        store=am.AppearanceStore(self.root,enabled=True); manager=am.AppearanceSessionManager(store)
        self._encounter(manager,"u1",self.t1); self._encounter(manager,"u1",self.t2)
        payload={"comparison_quality":"good","changes":[
            {"category":"hair_accessory","description":"比上次多了一枚黄色发卡",
             "confidence":0.93,"evidence":["face_detail"]},
            {"category":"upper_clothing_color","description":"上衣由红色换成黄色",
             "confidence":0.88,"evidence":["body"]},
            {"category":"health","description":"看起来生病了",
             "confidence":0.99,"evidence":["face_detail"]},
            {"category":"hair_style","description":"可能换了发型",
             "confidence":0.40,"evidence":["face_detail"]},
        ]}
        http=FakeHttp(payload); config=am.AppearanceVLMConfig("https://example/v1","key","vl-model")
        users=FakeUsers(self.root)
        result=am.appearance_changes_for_date(users,"2026-07-27",config,http)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["temporal_scope"],"cross_day")
        self.assertEqual([x["category"] for x in result[0]["changes"]],
                         ["hair_accessory","upper_clothing_color"])
        self.assertEqual(len(http.calls),1)
        request=http.calls[0][1]["json"]
        image_items=[x for x in request["messages"][0]["content"] if x["type"]=="image_url"]
        self.assertEqual(len(image_items),4)

        # 第二次读取命中comparison.json缓存，不应再次调用视觉模型。
        cached=am.appearance_changes_for_date(users,"2026-07-27",config,http)
        self.assertEqual(cached,result); self.assertEqual(len(http.calls),1)

    def test_remove_user_deletes_appearance_tree(self):
        index=self.root/"index.json"; photos=self.root/"photos"; appearances=self.root/"appearances"
        lib=user_library.UserLibrary(True,str(index),str(photos),str(appearances))
        uid=lib.enroll([1.0,0.0],None,self.t1)
        target=appearances/uid; target.mkdir(parents=True); (target/"private.jpg").write_bytes(b"x")
        self.assertTrue(lib.remove_user(uid)); self.assertFalse(target.exists())


if __name__=="__main__": unittest.main()
