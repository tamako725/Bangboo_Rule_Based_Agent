"""日记用本地绝区零知识与写作范例检索。

知识卡和范例不是当天事实，只能影响伊埃斯如何理解已经存在的结构化日志。
v1使用可解释的标签/别名/中文二元字符检索，不加载实时ASR进程里的BGE模型。
"""
from collections import Counter
import json
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parent
LORE_DIR=ROOT/"diary_knowledge"/"lore"
LORE_FILE=LORE_DIR/"core_lore_v1.json"
EXAMPLES_FILE=ROOT/"diary_knowledge"/"examples"/"diary_examples_v1.json"
MAX_LORE_CARDS=5
MAX_STYLE_EXAMPLES=2


def _load_items(path,key):
    try:value=json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError,ValueError,json.JSONDecodeError):return []
    items=value.get(key) if isinstance(value,dict) else None
    return [x for x in (items or []) if isinstance(x,dict) and x.get("id")]


def _load_lore_corpus(lore_file=None):
    """默认加载 lore 目录全部卡片；显式传文件时仅加载该文件，便于测试。"""
    if lore_file is not None:return _load_items(lore_file,"cards")
    result=[];seen=set()
    for path in sorted(LORE_DIR.glob("*.json")):
        for item in _load_items(path,"cards"):
            if item["id"] not in seen:seen.add(item["id"]);result.append(item)
    return result


def _compact(value):return re.sub(r"\s+","",str(value or "")).lower()


def _ngrams(text,n=2):
    text=_compact(text)
    return Counter(text[i:i+n] for i in range(max(0,len(text)-n+1)) if text[i:i+n].strip())


def _meaningful_context(data):
    terms=[];signals=set()
    for item in data.get("interaction_timeline") or []:
        audio=item.get("audio") or {};touch=item.get("touch") or {}
        physical=item.get("physical") or {};decision=item.get("decision") or {}
        text=str(audio.get("asr_text") or "").strip()
        if text:terms.append(text);signals.add("asr")
        intent=str(audio.get("semantic_intent") or "").strip()
        if intent and intent not in {"none","unknown"}:terms.append(intent)
        if touch.get("touch_detected"):
            signals.add("touch");terms.extend(("触摸",str(touch.get("touch_type") or ""),str(touch.get("touch_area") or "")))
        if physical.get("being_moved") or physical.get("shake_detected"):
            signals.add("physical");terms.extend(("被移动" if physical.get("being_moved") else "","晃动" if physical.get("shake_detected") else ""))
        state=str(physical.get("physical_state") or "")
        if state not in {"","idle","unknown","none"}:signals.add("physical");terms.append(state)
        fired=decision.get("fired_stimuli") or []
        if fired:signals.add("event");terms.extend(map(str,fired))
    for user in data.get("users") or []:
        counts=user.get("event_counts") or {}
        if counts:signals.add("event");terms.extend(map(str,counts))
    changes=data.get("appearance_changes") or []
    if changes:
        signals.add("appearance");terms.append("appearance_change 外观变化")
        for group in changes:
            for change in group.get("changes") or []:
                terms.extend((str(change.get("category") or ""),str(change.get("description") or "")))
    memories=data.get("relevant_profile_memories") or []
    for group in memories:
        for fact in group.get("memories") or []:
            terms.extend((str(fact.get("category") or ""),str(fact.get("predicate") or ""),str(fact.get("object") or "")))
    if not signals:terms.append("stable_only no_new_event")
    return " ".join(x for x in terms if x),signals


def _score(item,query,query_grams):
    score=0.0
    for trigger in item.get("triggers") or []:
        trigger=_compact(trigger)
        if trigger and trigger in query:score+=12.0+min(6.0,len(trigger))
    for tag in item.get("tags") or []:
        tag=_compact(tag)
        if tag and tag in query:score+=8.0+min(4.0,len(tag))
    blob=" ".join(map(str,(item.get("title"),item.get("tags"),item.get("triggers"),
                            item.get("aliases"),item.get("faction"),item.get("relations"))))
    grams=_ngrams(blob)
    overlap=sum(min(count,query_grams.get(token,0)) for token,count in grams.items())
    return score+min(12.0,overlap*0.8)


def _public_lore(card):
    return {key:card.get(key) for key in ("id","title","kind","aliases","faction","facts",
                                          "relations","eous_attitude","allowed_usage",
                                          "forbidden_claims") if card.get(key)}


def _public_example(example):
    return {key:example.get(key) for key in ("id","title","input_facts","writing_moves","example","do_not_copy")}


def _asr_texts(data):
    seen=set();result=[]
    for item in data.get("interaction_timeline") or []:
        text=str((item.get("audio") or {}).get("asr_text") or "").strip()
        key=_compact(text)
        if text and key not in seen:seen.add(key);result.append(text)
    return result


def _has_preference_contradiction(texts):
    positive=set();negative=set()
    for text in texts:
        compact=_compact(text).strip("。！？,.!?")
        match=re.search(r"(?:我)?(不喜欢|不爱|讨厌|喜欢|爱吃|爱)(.+)",compact)
        if not match:continue
        polarity,obj=match.groups();obj=obj.strip("了呀啊呢")
        if not obj:continue
        (negative if polarity in {"不喜欢","不爱","讨厌"} else positive).add(obj)
    return bool(positive & negative)


def _eligible_example(item,query,signals,data):
    example_id=item.get("id");texts=_asr_texts(data);joined=_compact(" ".join(texts))
    if example_id=="no_content_guard":return not signals
    if example_id=="contradiction_suspicion":return _has_preference_contradiction(texts)
    if example_id=="food_concern":return bool(re.search(r"(没|没有|不)(吃|吃饭|吃到)",joined))
    if example_id=="gentle_touch":return "touch" in signals
    if example_id=="being_shaken_angry":return "physical" in signals and any(x in query for x in ("晃动","shake","被移动"))
    if example_id=="appearance_notice":return "appearance" in signals
    if example_id=="ignored_unresolved":return any(x in joined for x in ("不理我","没有回答我","拒绝回应"))
    if example_id=="greeting_bias":return any(x in joined for x in ("你好","早上好","晚上好","晚安"))
    if example_id=="praise_smug":return any(x in query for x in ("praise","夸","厉害","聪明","真棒"))
    if example_id=="user_sad_companion":return any(x in query for x in ("难过","伤心","comfort_seeking","哭"))
    if example_id=="promise_responsibility":return any(x in joined for x in ("答应","承诺","下次","计划","一定会"))
    if example_id=="boundary_respect":return any(x in joined for x in ("不要","别碰","不想","拒绝","讨厌这样"))
    return True


def should_skip_incremental_generation(data):
    """同日已有正文且本轮没有可写信号时，本地跳过LLM，禁止稳定状态被文学化。"""
    _query,signals=_meaningful_context(data)
    return bool(str(data.get("current_diary") or "").strip()) and not signals


def retrieve_diary_knowledge(data,lore_limit=MAX_LORE_CARDS,example_limit=MAX_STYLE_EXAMPLES,
                             lore_file=None,examples_file=EXAMPLES_FILE):
    """返回可直接加入daily_data的检索结果；失败时安全降级为空列表。"""
    query,signals=_meaningful_context(data);compact=_compact(query);grams=_ngrams(compact)
    lore=[]
    corpus=_load_lore_corpus(lore_file)
    for index,item in enumerate(corpus):
        score=_score(item,compact,grams)
        if score>=8.0:lore.append((score,-index,item))
    examples=[]
    for index,item in enumerate(_load_items(examples_file,"examples")):
        if not _eligible_example(item,compact,signals,data):continue
        score=_score(item,compact,grams)
        if score>=8.0:examples.append((score,-index,item))
    lore.sort(reverse=True,key=lambda x:(x[0],x[1]));examples.sort(reverse=True,key=lambda x:(x[0],x[1]))
    # 无新事实时只保留明确的NO_APPENDABLE_CONTENT示例，防止世界观把稳定状态文学化。
    if not signals:
        examples=[x for x in examples if x[2].get("id")=="no_content_guard"]
        lore=[]
    selected=lore[:max(0,int(lore_limit))]
    selected_ids={x[2]["id"] for x in selected};by_id={x["id"]:x for x in corpus}
    for _score_value,_index,item in list(selected):
        if len(selected)>=max(0,int(lore_limit)):break
        for relation in item.get("relations") or []:
            target=relation.get("target") if isinstance(relation,dict) else None
            if target in by_id and target not in selected_ids:
                selected.append((0.0,0,by_id[target]));selected_ids.add(target);break
    return {"retrieved_lore":[_public_lore(x[2]) for x in selected],
            "retrieved_diary_examples":[_public_example(x[2]) for x in examples[:max(0,int(example_limit))]],
            "retrieval_meta":{"corpus":"diary_knowledge/2026-07-28.1","signals":sorted(signals)}}
