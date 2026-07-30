"""异步好感度评价：API主判，现有事件规则保底。"""
from __future__ import annotations
import json, os, queue, re, threading, time, uuid
from dataclasses import dataclass, field
from pathlib import Path
import requests

DEFAULT_MODEL="Qwen/Qwen3.5-9B"; MIN_CONFIDENCE=0.65
INTENSITY_DELTAS={"none":0.0,"light":0.05,"moderate":0.15,"strong":0.30}
SYSTEM_PROMPT='''你是邦布“伊埃斯”的长期关系评价器。判断这段互动是否应改变伊埃斯对当前用户的长期好感度。
这是用户正在直接与伊埃斯对话的片段；除非文本明确说的是第三方，否则“你”“邦布”“伊埃斯”“易艾斯”“一埃斯”都指当前的伊埃斯。
明确指向伊埃斯的喜欢、称赞、关心、分享和亲昵为positive；“讨厌你/邦布”“你不可爱/臭/笨”“不和你玩”“你去一边”、贬低比较、排斥和侮辱为negative，不能以“未明确指向”为由忽略。
只有确实谈论第三方、表达与伊埃斯无关的心情或物品喜恶、普通问答、单独且无上下文的“讨厌”、ASR含糊或行为归属不清时才用none。
综合连续上下文理解真诚、反讽、朋友式调侃、道歉、关心、侮辱和伤害行为。只输出一个JSON对象，不要Markdown：{"direction":"positive|negative|none","intensity":"none|light|moderate|strong","confidence":0.85,"reason":"不超过60个中文字符"}。confidence必须是0.0到1.0之间的JSON数字，禁止输出high/medium/low等文字。证据不足时降低confidence；不要为了给分而猜测。'''

@dataclass(frozen=True)
class FriendlinessAPIConfig:
    base_url:str; api_key:str; model:str=DEFAULT_MODEL; timeout_seconds:float=10.0
    @classmethod
    def from_env(cls):
        path=Path(os.getenv("BOMBU_LLM_CONFIG_PATH","diary/llm_config.json"))
        try: local=json.loads(path.read_text(encoding="utf-8"))
        except (OSError,ValueError,TypeError,json.JSONDecodeError): local={}
        url=(os.getenv("BOMBU_FRIENDLINESS_LLM_BASE_URL") or os.getenv("BOMBU_LLM_BASE_URL") or str(local.get("base_url", ""))).strip().rstrip("/")
        model=(os.getenv("BOMBU_FRIENDLINESS_LLM_MODEL") or str(local.get("friendliness_model",DEFAULT_MODEL))).strip()
        key=(os.getenv("BOMBU_FRIENDLINESS_LLM_API_KEY") or os.getenv("BOMBU_LLM_API_KEY") or "").strip()
        if not key and local.get("api_key_file"):
            key_path=Path(str(local["api_key_file"])); key_path=key_path if key_path.is_absolute() else path.parent/key_path
            try:key=key_path.read_text(encoding="utf-8").strip()
            except OSError:pass
        timeout=float(os.getenv("BOMBU_FRIENDLINESS_LLM_TIMEOUT",str(local.get("friendliness_timeout_seconds",10))))
        if not url or not key or not model:raise ValueError("好感度API配置不完整")
        return cls(url,key,model,timeout)

@dataclass
class InteractionSegment:
    interaction_id:str;user_id:str;started_at:float;updated_at:float
    texts:list[str]=field(default_factory=list);events:list[str]=field(default_factory=list);observations:list[dict]=field(default_factory=list)

@dataclass(frozen=True)
class EvaluationResult:
    interaction_id:str;user_id:str;source:str;delta:float;confidence:float;reason:str;rule_events:tuple[str,...];processed_at:float

def _extract_json(text):
    text=str(text or "").strip(); fenced=re.search(r"```(?:json)?\s*(\{.*?\})\s*```",text,re.S); candidate=fenced.group(1) if fenced else text
    if not candidate.startswith("{"):
        match=re.search(r"\{.*\}",candidate,re.S)
        if not match:raise ValueError("模型没有返回JSON对象")
        candidate=match.group(0)
    value=json.loads(candidate)
    if not isinstance(value,dict):raise ValueError("模型结果不是JSON对象")
    return value

def _validated(value):
    direction=str(value.get("direction") or "").lower();intensity=str(value.get("intensity") or "").lower();raw_confidence=value.get("confidence")
    if isinstance(raw_confidence,str) and raw_confidence.lower() in {"low","medium","high"}:raw_confidence={"low":0.35,"medium":0.60,"high":0.85}[raw_confidence.lower()]
    confidence=float(raw_confidence);reason=" ".join(str(value.get("reason") or "").split())[:120]
    if direction not in {"positive","negative","none"} or intensity not in INTENSITY_DELTAS:raise ValueError("模型枚举值非法")
    if not 0<=confidence<=1:raise ValueError("confidence越界")
    if direction=="none":intensity="none"
    elif intensity=="none":raise ValueError("非中立方向不能使用none强度")
    delta=INTENSITY_DELTAS[intensity]
    return (-delta if direction=="negative" else delta),confidence,reason

def evaluate_segment(segment,config,http_client=requests):
    payload=json.dumps({"texts":segment.texts,"events":segment.events,
                        "observations":segment.observations},ensure_ascii=False)
    response=http_client.post(config.base_url+"/chat/completions",headers={"Authorization":"Bearer "+config.api_key,"Content-Type":"application/json"},json={"model":config.model,"messages":[{"role":"system","content":SYSTEM_PROMPT},{"role":"user","content":payload}],"temperature":0.0,"max_tokens":300,"response_format":{"type":"json_object"},"enable_thinking":False},timeout=(3.0,config.timeout_seconds))
    response.raise_for_status();content=response.json()["choices"][0]["message"]["content"]
    return _validated(_extract_json(content))

class FriendlinessEvaluationManager:
    def __init__(self,config=None,debounce_seconds=4.0,evaluator=evaluate_segment,clock=time.time):
        self.config=config;self.debounce_seconds=debounce_seconds;self.evaluator=evaluator;self.clock=clock;self._pending={};self._active_text={};self._jobs=queue.Queue();self._results=queue.Queue();self._lock=threading.Lock();self._closed=False
        self._worker=threading.Thread(target=self._run,name="friendliness-api",daemon=True);self._worker.start()
    @classmethod
    def from_env(cls):
        try:config=FriendlinessAPIConfig.from_env()
        except (OSError,ValueError) as exc:print(f"[Friendliness] API配置不可用，将使用规则保底：{exc}",flush=True);config=None
        return cls(config=config)
    def observe(self,user_id,fired_stimuli,audio_state,vision_state,touch_state,physical_state,now=None):
        if self._closed or not user_id:return
        now=self.clock() if now is None else now;text=" ".join(str((audio_state or {}).get("asr_text") or "").split());previous=self._active_text.get(user_id);new_text=text[:500] if text and text!=previous else "";self._active_text[user_id]=text or None
        events=[str(x) for x in (fired_stimuli or []) if x]
        if new_text or events:
            with self._lock:
                segment=self._pending.get(user_id)
                if segment is None:segment=InteractionSegment(uuid.uuid4().hex,user_id,now,now);self._pending[user_id]=segment
                segment.updated_at=now
                if new_text and new_text not in segment.texts:segment.texts.append(new_text);segment.texts[:]=segment.texts[-8:]
                segment.events.extend(events);segment.events[:]=segment.events[-40:]
                observation={"face_emotion":(vision_state or {}).get("face_emotion"),"hand_gesture":(vision_state or {}).get("hand_gesture"),"touch_type":(touch_state or {}).get("touch_type"),"physical_state":(physical_state or {}).get("physical_state")}
                if observation not in segment.observations:segment.observations.append(observation);segment.observations[:]=segment.observations[-8:]
        self.tick(now)
    def tick(self,now=None):
        now=self.clock() if now is None else now;ready=[]
        with self._lock:
            for uid,segment in list(self._pending.items()):
                if now-segment.updated_at>=self.debounce_seconds:ready.append(segment);del self._pending[uid]
        for segment in ready:self._jobs.put(segment)
    def _run(self):
        while True:
            segment=self._jobs.get()
            if segment is None:return
            source="rule_fallback";delta=confidence=0.0;reason="API不可用，使用现有规则"
            if self.config is not None:
                try:
                    delta,confidence,reason=self.evaluator(segment,self.config)
                    if confidence<MIN_CONFIDENCE:raise ValueError(f"置信度不足({confidence:.2f})")
                    source="llm"
                except Exception as exc:reason=f"API评价失败，使用现有规则：{type(exc).__name__}: {exc}";print(f"[Friendliness] {reason}",flush=True)
            self._results.put(EvaluationResult(segment.interaction_id,segment.user_id,source,delta,confidence,reason,tuple(segment.events),self.clock()))
    def drain_results(self):
        result=[]
        while True:
            try:result.append(self._results.get_nowait())
            except queue.Empty:return result
    def close(self):
        if self._closed:return
        self._closed=True;self.tick(float("inf"));self._jobs.put(None)
