"""长期用户画像：从明确ASR自述积累可溯源事实，并为日记检索少量相关记忆。

与UserLibrary的边界：
    - UserLibrary回答“当前人脸是谁”，本模块回答“这个人明确告诉过我们什么”。
    - 不使用脸、身体、声音推断性别、年龄、健康、民族等个人属性。
    - 不从生成日记反推事实；每条正式事实必须带原始ASR证据、时间和user_id。
    - facts.jsonl是追加式事实事件账本；current_profile.json是可重建的当前视图，不是事实源。
"""
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time

PROFILE_MEMORY_ENABLED=True
PROFILE_SCHEMA_VERSION=1
PROFILE_MIN_EXPLICIT_CONFIDENCE=0.80
PROFILE_MAX_FACTS_PER_USER=500
PROFILE_MAX_CANDIDATES_PER_USER=100
PROFILE_DIARY_MEMORY_LIMIT=8
# ASR结果与视频主用户框由不同线程更新。同一句话落盘的那一帧可能刚好没有人体框，
# 但前后数秒已有稳定的已确认身份。只在窗口内所有邻近身份都一致时才做保守归属；若
# 窗口里出现换人或完全没有身份，宁可不记，也不把A说的话写到B的画像里。
PROFILE_ASR_ATTRIBUTION_WINDOW_SECONDS=8.0

ALLOWED_CATEGORIES={
    "identity_self_description","preference","dislike","interest","habit","communication_preference",
    "relationship","life_event","education","work","residence","goal","plan","important_date",
    "pet","possession","boundary","experience","promise","other_explicit",
}
# 这些类别不做自动长期收集；未来若产品增加明确同意流程，再单独开放。
BLOCKED_CATEGORIES={"health","medical","politics","religion","sexual_orientation","ethnicity",
                    "biometric","disability","pregnancy","financial_account","password","credential"}
VALID_SENSITIVITY={"normal","personal","sensitive"}
VALID_DIARY_USAGE={"allowed","when_relevant","never"}


def _atomic_json(path,payload):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=None
    try:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=path.parent,
                prefix=f".{path.name}.",suffix=".tmp",delete=False) as out:
            temp=out.name;json.dump(payload,out,ensure_ascii=False,indent=2);out.flush();os.fsync(out.fileno())
        os.replace(temp,path)
    except OSError:
        if temp:
            try:os.unlink(temp)
            except OSError:pass
        raise


def _append_jsonl(path,item):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("a",encoding="utf-8") as out:
        out.write(json.dumps(item,ensure_ascii=False,separators=(",",":"))+"\n");out.flush();os.fsync(out.fileno())


def _normalize_text(value,limit=300):
    return " ".join(str(value or "").strip().split())[:limit]


def _canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"))


def _fact_id(user_id,category,predicate,obj,evidence,source_timestamp):
    raw="|".join((user_id,category,predicate,_canonical(obj),evidence,f"{float(source_timestamp):.3f}"))
    return "fact_"+hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class UserProfileStore:
    def __init__(self,root="user_library/profiles",enabled=True):
        self.root=Path(root);self.enabled=bool(enabled and PROFILE_MEMORY_ENABLED)

    def user_dir(self,user_id):
        safe=re.sub(r"[^A-Za-z0-9_-]","_",str(user_id))[:80]
        return self.root/safe

    def _read_jsonl(self,path,limit):
        if not Path(path).exists():return []
        result=[]
        try:
            with Path(path).open(encoding="utf-8") as src:
                for line in src:
                    try:item=json.loads(line)
                    except json.JSONDecodeError:continue
                    if isinstance(item,dict):result.append(item)
                    if len(result)>=limit:break
        except OSError:return []
        return result

    def fact_events(self,user_id):
        return self._read_jsonl(self.user_dir(user_id)/"facts.jsonl",PROFILE_MAX_FACTS_PER_USER*3)

    def candidates(self,user_id):
        return self._read_jsonl(self.user_dir(user_id)/"candidates.jsonl",PROFILE_MAX_CANDIDATES_PER_USER)

    def active_facts(self,user_id):
        events=self.fact_events(user_id);facts={};inactive=set()
        for event in events:
            kind=event.get("event_type")
            if kind=="fact" and event.get("fact_id"):facts[event["fact_id"]]=event
            elif kind in {"supersede","delete"}:
                inactive.update(x for x in event.get("fact_ids",[]) if isinstance(x,str))
        return [fact for fid,fact in facts.items() if fid not in inactive]

    def append_fact(self,user_id,item):
        if not self.enabled:return None,False
        fact_id=_fact_id(user_id,item["category"],item["predicate"],item["object"],
                         item["evidence"],item["source_timestamp"])
        if any(x.get("fact_id")==fact_id for x in self.fact_events(user_id)):
            return fact_id,False
        record={"schema_version":PROFILE_SCHEMA_VERSION,"event_type":"fact","fact_id":fact_id,
                "subject_user_id":user_id,"category":item["category"],"predicate":item["predicate"],
                "object":item["object"],"evidence":item["evidence"],
                "source_timestamp":float(item["source_timestamp"]),"source_date":item["source_date"],
                "confidence":round(float(item["confidence"]),3),"sensitivity":item["sensitivity"],
                "diary_usage":item["diary_usage"],"temporal_status":item.get("temporal_status","current"),
                "valid_from":item.get("valid_from"),"valid_until":item.get("valid_until"),
                "created_at":time.time()}
        _append_jsonl(self.user_dir(user_id)/"facts.jsonl",record);self.materialize(user_id)
        return fact_id,True

    def append_candidate(self,user_id,item):
        if not self.enabled:return False
        key=hashlib.sha256(_canonical(item).encode("utf-8")).hexdigest()[:16]
        if any(x.get("candidate_id")=="candidate_"+key for x in self.candidates(user_id)):return False
        record={"schema_version":1,"candidate_id":"candidate_"+key,"user_id":user_id,
                "status":"candidate","not_for_diary":True,"created_at":time.time(),**item}
        _append_jsonl(self.user_dir(user_id)/"candidates.jsonl",record);return True

    def supersede(self,user_id,fact_ids,evidence,source_timestamp,reason="corrected"):
        valid={x["fact_id"] for x in self.active_facts(user_id)}
        targets=sorted(set(fact_ids)&valid)
        if not targets:return False
        event={"schema_version":1,"event_type":"supersede","fact_ids":targets,"reason":reason,
               "evidence":_normalize_text(evidence),"source_timestamp":float(source_timestamp),"created_at":time.time()}
        _append_jsonl(self.user_dir(user_id)/"facts.jsonl",event);self.materialize(user_id);return True

    def delete_fact(self,user_id,fact_id,reason="manual_delete"):
        if fact_id not in {x["fact_id"] for x in self.active_facts(user_id)}:return False
        event={"schema_version":1,"event_type":"delete","fact_ids":[fact_id],"reason":reason,"created_at":time.time()}
        _append_jsonl(self.user_dir(user_id)/"facts.jsonl",event);self.materialize(user_id);return True

    def materialize(self,user_id):
        """从事件账本生成精简当前视图；证据与时间仍完整保留在 facts.jsonl。"""
        facts=self.active_facts(user_id);by_category=defaultdict(list)
        generic_predicates={"likes","喜欢","dislikes","不喜欢","讨厌","is","是",
                            "has","有","daily_commute"}
        for fact in facts:
            category=fact.get("category","other_explicit")
            obj=fact.get("object")
            if isinstance(obj,(dict,list)):
                value=json.dumps(obj,ensure_ascii=False,separators=(",",":"))
            else:value=_normalize_text(obj,300)
            predicate=_normalize_text(fact.get("predicate"),80)
            # preference/dislike/habit 等类别本身已表达语义；仅在谓词承载额外
            # 信息时保留为“谓词：对象”，避免关系、计划等被压缩后含义不明。
            if predicate and predicate not in generic_predicates and category not in {"preference","dislike","interest","habit"}:
                value=f"{predicate}：{value}"
            if value and value not in by_category[category]:by_category[category].append(value)
        payload={"schema_version":2,"user_id":user_id,"updated_at":time.time(),
                 "fact_count":len(facts),"categories":dict(sorted(by_category.items()))}
        _atomic_json(self.user_dir(user_id)/"current_profile.json",payload);return payload

    def delete_user(self,user_id):
        import shutil
        target=self.user_dir(user_id)
        if target.exists():shutil.rmtree(target,ignore_errors=True)

    def relevant_memories(self,user_id,query_text,limit=PROFILE_DIARY_MEMORY_LIMIT):
        """保守检索：敏感事实只有当前话题命中关键词时才允许进入日记上下文。"""
        query=re.sub(r"\s+","",str(query_text or ""));scored=[]
        relationship_terms="女朋友男朋友前女友前男友恋爱分手对象伴侣"
        for fact in self.active_facts(user_id):
            if fact.get("diary_usage")=="never":continue
            blob=_normalize_text(_canonical({"p":fact.get("predicate"),"o":fact.get("object")}),500)
            compact=re.sub(r"\s+","",blob)
            tokens={compact[i:i+2] for i in range(max(0,len(compact)-1)) if compact[i:i+2].strip()}
            overlap=sum(1 for token in tokens if token in query)
            sensitive=fact.get("sensitivity")=="sensitive"
            relationship=fact.get("category")=="relationship"
            if sensitive or relationship:
                names=re.findall(r"[\u4e00-\u9fff]{2,8}",compact)
                if not any(name in query for name in names) and not any(ch in query for ch in relationship_terms):
                    continue
            score=overlap*10+float(fact.get("source_timestamp",0))/1e10
            if overlap or fact.get("diary_usage")=="allowed":scored.append((score,fact))
        scored.sort(key=lambda x:x[0],reverse=True)
        return [{k:f.get(k) for k in ("fact_id","category","predicate","object","temporal_status",
                "source_date","sensitivity","diary_usage")} for _,f in scored[:limit]]


@dataclass(frozen=True)
class ProfileExtractionConfig:
    base_url:str;api_key:str;model:str;timeout_connect:float=5;timeout_read:float=180;max_tokens:int=1400;temperature:float=0.0
    @classmethod
    def from_diary_config(cls,config):return cls(config.base_url,config.api_key,config.model)


def _extract_json(text):
    text=str(text or "").strip();match=re.search(r"```(?:json)?\s*(\{.*?\})\s*```",text,re.S)
    if match:text=match.group(1)
    else:
        start=text.find("{");end=text.rfind("}")
        if start>=0 and end>start:text=text[start:end+1]
    return json.loads(text)


def _utterances_by_user(data):
    result=defaultdict(list)
    for item in data.get("interaction_timeline") or []:
        user=item.get("user") or {};uid=user.get("user_id");audio=item.get("audio") or {}
        text=_normalize_text(audio.get("asr_text"),500)
        if uid and text:
            result[uid].append({"timestamp":item.get("timestamp_raw") or item.get("timestamp"),
                                "local_time":item.get("local_time"),"text":text})
    return result


def _find_source_timestamp(data,user_id,evidence,user_lib):
    evidence_compact=re.sub(r"\s+","",evidence)
    for attributed_uid,text,timestamp in _attributed_source_utterances(data,user_lib):
        if attributed_uid!=user_id:continue
        if evidence_compact and evidence_compact in re.sub(r"\s+","",text):return timestamp
    return None


def _attributed_source_utterances(data,user_lib):
    """返回(user_id, text)；修复ASR快照与已确认身份偶发错帧的问题。"""
    source=data.get("_profile_source_interactions") or []
    known=[]
    valid_users=set(getattr(user_lib,"users",{}))
    for item in source:
        uid=(item.get("user") or {}).get("user_id")
        if uid in valid_users:
            known.append((float(item.get("timestamp",0)),uid))

    attributed=[]
    for item in source:
        text=_normalize_text((item.get("audio") or {}).get("asr_text"),500)
        if not text:continue
        uid=(item.get("user") or {}).get("user_id")
        if uid not in valid_users:
            stamp=float(item.get("timestamp",0))
            nearby={known_uid for known_stamp,known_uid in known
                    if abs(known_stamp-stamp)<=PROFILE_ASR_ATTRIBUTION_WINDOW_SECONDS}
            uid=next(iter(nearby)) if len(nearby)==1 else None
        if uid:attributed.append((uid,text,float(item.get("timestamp",0))))
    return attributed


def _contains_explicit_memory_cue(text):
    """仅用于发现“模型漏提取”；它不直接生成事实，事实仍须通过证据校验。"""
    compact=re.sub(r"\s+","",str(text or ""))
    cues=("我喜欢","我最喜欢","我讨厌","我不喜欢","我叫","我是","我在","我住",
          "我来自","我计划","我打算","我的目标","我女朋友","我男朋友","我前女友",
          "我前男友","我每周","我每天","我通常","我习惯","周一","周二","周三",
          "周四","周五","周六","周日")
    return any(cue in compact for cue in cues)


def update_profiles_from_daily_data(data,user_lib,store,config,http_client=None):
    """从本轮新增且已归属到确认用户的ASR提取画像。返回本轮是否处理成功。"""
    if not store.enabled:return {"status":"disabled","facts_added":0,"candidates_added":0}
    grouped=defaultdict(list)
    for uid,text,_timestamp in _attributed_source_utterances(data,user_lib):grouped[uid].append(text)
    if not grouped:return {"status":"no_explicit_asr","facts_added":0,"candidates_added":0}
    if http_client is None:
        try:import requests as http_client
        except ImportError as exc:raise RuntimeError("用户画像提取缺少requests") from exc
    total_facts=0;total_candidates=0;validated_items=0
    for uid,utterances in grouped.items():
        # 去重后最多40句，避免连续采样把同一句反复交给提取模型。
        unique=[]
        for text in utterances:
            if text not in unique:unique.append(text)
        unique=unique[:40]
        active=[{k:f.get(k) for k in ("fact_id","category","predicate","object","temporal_status")}
                for f in store.active_facts(uid)][-100:]
        prompt=("你是严格的用户长期画像事实提取器。utterances来自自动语音识别，可能有同音字、近音词、漏字和错误断句。"
                "提取前先在内部结合相邻utterances和完整句子语境判断是否存在明显误识别；例如明确在称呼机器人时，"
                "‘不帮助’可能是‘邦布’的近音误识别。只有语音相似性与上下文共同提供强证据时才可按修正后的含义理解，"
                "不能为了产生画像事实而主动补全或改写。无法确定、修正会改变否定关系，或涉及姓名、身份、关系、计划、"
                "喜欢与不喜欢等关键事实时，必须保留原文含义或不提取。不要输出分析过程。"
                "只从utterances中用户明确自述的内容提取，不猜测，不从语气/外观推断。"
                "证据evidence必须逐字来自某条utterance。允许类别："+",".join(sorted(ALLOWED_CATEGORIES))+"。"
                "禁止健康、政治、宗教、性取向、民族、生物特征、残疾、怀孕、账号密码。恋爱关系可记录但sensitivity必须为sensitive，"
                "diary_usage必须为when_relevant。一次行为形成的习惯/性格只放candidates，不进facts。纠正旧信息时在supersedes中列出"
                "active_facts里的fact_id。严格输出JSON，不要Markdown：{facts:[{category,predicate,object,evidence,confidence,sensitivity,"
                "diary_usage,temporal_status,valid_from,valid_until,supersedes_fact_ids}],candidates:[{category,description,evidence,confidence}]}。"
                "object必须是字符串、数字、布尔或简短JSON对象。当前用户="+uid+"。"
                "\nactive_facts="+json.dumps(active,ensure_ascii=False)+"\nutterances="+json.dumps(unique,ensure_ascii=False))
        payload=None;last_parse_error=None;request_messages=[{"role":"user","content":prompt}]
        for attempt in range(2):
            response=http_client.post(config.base_url+"/chat/completions",
                headers={"Authorization":"Bearer "+config.api_key,"Content-Type":"application/json"},
                json={"model":config.model,"messages":request_messages,
                      "temperature":config.temperature,"max_tokens":config.max_tokens},
                timeout=(config.timeout_connect,config.timeout_read))
            if not 200<=int(response.status_code)<300:raise RuntimeError(f"用户画像提取HTTP {response.status_code}")
            content=""
            try:
                content=response.json()["choices"][0]["message"]["content"]
                payload=_extract_json(content)
                if not isinstance(payload,dict):raise TypeError("payload不是对象")
                break
            except (ValueError,TypeError,KeyError,IndexError,json.JSONDecodeError) as exc:
                last_parse_error=exc
                if attempt==0:
                    request_messages += [{"role":"assistant","content":str(content or "")[:4000]},
                        {"role":"user","content":"上一个响应不是可解析的完整JSON。请重新输出且只输出一个完整JSON对象，必须包含facts和candidates数组；不要Markdown、解释或截断。"}]
        if payload is None:raise RuntimeError("用户画像提取响应结构异常（重试后仍无有效JSON）") from last_parse_error
        all_compact=[re.sub(r"\s+","",x) for x in unique]
        for raw in payload.get("facts") or []:
            if not isinstance(raw,dict):continue
            category=_normalize_text(raw.get("category"),60);predicate=_normalize_text(raw.get("predicate"),80)
            evidence=_normalize_text(raw.get("evidence"),500)
            try:confidence=float(raw.get("confidence",0))
            except (TypeError,ValueError):continue
            if (category not in ALLOWED_CATEGORIES or category in BLOCKED_CATEGORIES or not predicate or
                    confidence<PROFILE_MIN_EXPLICIT_CONFIDENCE or not evidence or
                    not any(re.sub(r"\s+","",evidence) in text for text in all_compact)):continue
            object_value=raw.get("object")
            # 防止模型把active_facts里的旧对象套到一句不相关的新证据上。字符串对象
            # 必须能在ASR原话中直接找到；复杂对象仍由后续人工审计，不做常识补全。
            evidence_compact=re.sub(r"\s+","",evidence)
            object_compact=re.sub(r"\s+","",object_value) if isinstance(object_value,str) else ""
            if isinstance(object_value,str) and object_compact not in evidence_compact:continue
            # “不去爬山”不能被active_facts诱导成“计划去爬山”。计划谓词遇到直接
            # 否定时只允许用于停用旧计划，不允许新增同方向事实。
            if category=="plan" and object_compact and ("不"+object_compact) in evidence_compact:continue
            timestamp=_find_source_timestamp(data,uid,evidence,user_lib)
            if timestamp is None:continue
            validated_items+=1
            sensitivity=raw.get("sensitivity") if raw.get("sensitivity") in VALID_SENSITIVITY else "personal"
            usage=raw.get("diary_usage") if raw.get("diary_usage") in VALID_DIARY_USAGE else "when_relevant"
            if category=="relationship":sensitivity="sensitive";usage="when_relevant"
            supersedes=[x for x in raw.get("supersedes_fact_ids",[]) if isinstance(x,str)]
            if supersedes:store.supersede(uid,supersedes,evidence,timestamp)
            semantic_duplicate=any(f.get("category")==category and f.get("predicate")==predicate
                and _canonical(f.get("object"))==_canonical(object_value) and f.get("temporal_status","current")==_normalize_text(raw.get("temporal_status") or "current",30)
                for f in store.active_facts(uid))
            if semantic_duplicate:continue
            _,added=store.append_fact(uid,{"category":category,"predicate":predicate,"object":object_value,
                "evidence":evidence,"source_timestamp":timestamp,"source_date":data["date"],"confidence":confidence,
                "sensitivity":sensitivity,"diary_usage":usage,"temporal_status":_normalize_text(raw.get("temporal_status") or "current",30),
                "valid_from":raw.get("valid_from"),"valid_until":raw.get("valid_until")})
            total_facts+=int(added)
        for raw in payload.get("candidates") or []:
            if not isinstance(raw,dict):continue
            evidence=_normalize_text(raw.get("evidence"),500);category=_normalize_text(raw.get("category"),60)
            if category in BLOCKED_CATEGORIES or not evidence or not any(re.sub(r"\s+","",evidence) in x for x in all_compact):continue
            validated_items+=1
            total_candidates+=int(store.append_candidate(uid,{"category":category,
                "description":_normalize_text(raw.get("description"),200),"evidence":evidence,
                "confidence":raw.get("confidence",0),"source_date":data["date"]}))
    # 普通问候没有长期事实是正常的；但本轮含明显第一人称长期自述而模型给出空结果时，
    # 不能谎报成功并让日记清掉原始日志。抛错会使生成流程保留日志，便于修复后安全重试。
    explicit=[text for values in grouped.values() for text in values if _contains_explicit_memory_cue(text)]
    if explicit and validated_items==0:
        raise RuntimeError("检测到明确用户自述，但画像模型没有返回可验证事实")
    return {"status":"ok","facts_added":total_facts,"candidates_added":total_candidates}
