"""已识别用户的会面外观记忆：保存最佳头部/人体图，并比较相邻会面的可见变化。

设计边界：
    - 人脸身份库仍是“这个人是谁”的唯一依据；本模块绝不通过衣服、身材或全身图
      决定user_id，也不生成/保存用于身份匹配的身体embedding。
    - 实时循环只做便宜的裁剪、质量评分和本地落盘，不在视频线程调用网络视觉模型。
      视觉比较在日记生成前执行并缓存，避免摄像头画面因API延迟卡顿。
    - 比较结果只允许发饰、发型、眼镜、耳饰、服装、鞋帽和随身物品等非敏感类别；
      年龄、体重、健康、肤色、性别、残疾、情绪/精神状态等推断即使模型返回也丢弃。
    - “没看见”不等于“没有”。模型必须把遮挡/裁剪不足输出为uncertain/not_visible，
      只有两次都清楚可见且置信度足够的变化才允许交给日记。
"""

from dataclasses import dataclass
from datetime import datetime
import base64
import json
import math
import os
from pathlib import Path
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import shutil
import time

import cv2

APPEARANCE_MEMORY_ENABLED = True
APPEARANCE_SAMPLE_INTERVAL_SECONDS = 1.0
APPEARANCE_ABSENCE_END_SECONDS = 15.0
APPEARANCE_MAX_ENCOUNTERS_PER_USER = 5
APPEARANCE_MIN_BODY_AREA_RATIO = 0.08
APPEARANCE_MIN_IMAGE_EDGE = 48
APPEARANCE_CHANGE_MIN_CONFIDENCE = 0.75

# 明确采用允许列表。自由文本里的敏感推断很难靠事后关键词百分之百拦住，所以只有
# category落在这里、且description长度受限的条目才可能进入日记数据。
MENTIONABLE_CATEGORIES = {
    "hair_style", "hair_color", "hair_accessory", "hat", "glasses", "earrings",
    "upper_clothing", "upper_clothing_color", "outerwear", "lower_clothing",
    "lower_clothing_color", "shoes", "bag", "visible_accessory", "other_clothing",
}
FORBIDDEN_TEXT_RE = re.compile(
    r"(胖|瘦|体重|年龄|老了|年轻|性别|男人|女人|男生|女生|肤色|皮肤颜色|"
    r"生病|疾病|残疾|怀孕|精神|抑郁|焦虑|健康状况|种族|民族|宗教|性取向)"
)


def _appearance_timezone():
    """与日记使用同一个BOMBU_DIARY_TIMEZONE，避免UTC午夜附近快照被分到错误日期。"""
    name=os.getenv("BOMBU_DIARY_TIMEZONE","").strip()
    if not name: return datetime.now().astimezone().tzinfo
    try: return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        # 实时视觉链路不应因时区拼错而崩溃；退回系统时区并打印明确提示。
        print(f"[AppearanceMemory] 未知时区{name!r}，退回系统本地时区")
        return datetime.now().astimezone().tzinfo


def _atomic_json(path, payload):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _atomic_image(path, image):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".tmp" + path.suffix)
    if not cv2.imwrite(str(tmp), image):
        return False
    os.replace(tmp, path)
    return True


def _image_quality(image):
    """用分辨率和Laplacian清晰度给候选图排序；只做相对选择，不声称是感知质量真值。"""
    if image is None or getattr(image, "size", 0) == 0:
        return 0.0
    height, width = image.shape[:2]
    if min(height, width) < APPEARANCE_MIN_IMAGE_EDGE:
        return 0.0
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    pixels = min(height * width, 1_000_000) / 1_000_000
    return round(math.log1p(max(0.0, sharpness)) + pixels, 4)


class AppearanceStore:
    """每位用户最多保留最近若干次会面；原图与身份库index.json分开存放。"""

    def __init__(self, root="user_library/appearances", enabled=None):
        self.enabled = APPEARANCE_MEMORY_ENABLED if enabled is None else bool(enabled)
        self.root = Path(root)

    def user_dir(self, user_id):
        # user_id由UserLibrary生成，但仍限制字符，防止未来调用方把路径片段传进来。
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(user_id))[:80]
        return self.root / safe

    def create_encounter(self, user_id, now=None):
        if not self.enabled: return None
        now = time.time() if now is None else float(now)
        stamp = datetime.fromtimestamp(now, _appearance_timezone())
        encounter_id = stamp.strftime("%Y%m%dT%H%M%S") + f"_{int(now * 1000) % 1000:03d}"
        folder = self.user_dir(user_id) / "encounters" / encounter_id
        folder.mkdir(parents=True, exist_ok=False)
        manifest = {
            "schema_version": 1, "encounter_id": encounter_id, "user_id": user_id,
            "date": stamp.strftime("%Y-%m-%d"), "started_at": now, "updated_at": now,
            "status": "active", "face_detail": None, "body": None,
        }
        self.save_manifest(folder, manifest)
        return folder

    def load_manifest(self, folder):
        try:
            value = json.loads((Path(folder) / "snapshot.json").read_text(encoding="utf-8"))
            return value if value.get("schema_version") == 1 else None
        except (OSError, json.JSONDecodeError, AttributeError):
            return None

    def save_manifest(self, folder, manifest):
        _atomic_json(Path(folder) / "snapshot.json", manifest)

    def list_encounters(self, user_id):
        base = self.user_dir(user_id) / "encounters"
        if not base.exists(): return []
        result=[]
        for folder in base.iterdir():
            if not folder.is_dir(): continue
            manifest=self.load_manifest(folder)
            if manifest is not None: result.append((folder,manifest))
        return sorted(result,key=lambda item:(float(item[1].get("started_at",0)),item[0].name))

    def delete_user(self, user_id):
        target=self.user_dir(user_id)
        if target.exists(): shutil.rmtree(target, ignore_errors=True)

    def prune(self, user_id):
        items=self.list_encounters(user_id)
        for folder,_ in items[:-APPEARANCE_MAX_ENCOUNTERS_PER_USER]:
            shutil.rmtree(folder, ignore_errors=True)


class AppearanceSessionManager:
    """把逐帧识别整理成会面快照；同一会面只保留质量最好的头部图和人体图。"""

    def __init__(self, store):
        self.store=store; self.user_id=None; self.folder=None; self.manifest=None
        self.last_seen_at=None; self.last_sample_at=0.0

    def _finish(self, now):
        if self.manifest is not None:
            self.manifest["status"]="complete"; self.manifest["ended_at"]=float(now)
            self.manifest["updated_at"]=float(now); self.store.save_manifest(self.folder,self.manifest)
            self.store.prune(self.user_id)
        self.user_id=None; self.folder=None; self.manifest=None; self.last_seen_at=None
        self.last_sample_at=0.0

    def close(self, now=None):
        self._finish(time.time() if now is None else now)

    def update(self, user_id, identity_confirmed, frame, body_bbox, face_detail, now=None):
        """identity_confirmed在换人候选期间必须为False，防止把新人物写到旧身份名下。"""
        if not self.store.enabled: return None
        now=time.time() if now is None else float(now)
        if not identity_confirmed or user_id is None or frame is None or body_bbox is None:
            if self.manifest is not None and self.last_seen_at is not None:
                if now-self.last_seen_at >= APPEARANCE_ABSENCE_END_SECONDS: self._finish(now)
            return self.manifest
        if self.user_id != user_id:
            if self.manifest is not None: self._finish(now)
            self.user_id=user_id; self.folder=self.store.create_encounter(user_id,now)
            self.manifest=self.store.load_manifest(self.folder); self.last_sample_at=0.0
        self.last_seen_at=now
        if now-self.last_sample_at < APPEARANCE_SAMPLE_INTERVAL_SECONDS: return self.manifest
        self.last_sample_at=now

        frame_h,frame_w=frame.shape[:2]; x1,y1,x2,y2=[int(v) for v in body_bbox]
        x1=max(0,min(frame_w-1,x1)); x2=max(0,min(frame_w,x2))
        y1=max(0,min(frame_h-1,y1)); y2=max(0,min(frame_h,y2))
        body=frame[y1:y2,x1:x2].copy() if x2>x1 and y2>y1 else None
        body_area=((x2-x1)*(y2-y1))/max(1,frame_w*frame_h)
        candidates=(("face_detail",face_detail),
                    ("body",body if body_area>=APPEARANCE_MIN_BODY_AREA_RATIO else None))
        changed=False
        for kind,image in candidates:
            quality=_image_quality(image); previous=self.manifest.get(kind) or {}
            if quality<=float(previous.get("quality",0)): continue
            filename=kind+".jpg"
            if _atomic_image(self.folder/filename,image):
                self.manifest[kind]={"file":filename,"quality":quality,"captured_at":now}
                changed=True
        if changed:
            # 日记可能在会面仍进行时按D生成过一次comparison.json。之后若选出了更好的
            # 头部/人体图，旧比较已经不再对应当前快照，必须删除；下一次生成会重新比较。
            comparison_cache = self.folder / "comparison.json"
            if comparison_cache.exists():
                try: comparison_cache.unlink()
                except OSError: pass
            self.manifest["updated_at"]=now; self.store.save_manifest(self.folder,self.manifest)
        return self.manifest


@dataclass(frozen=True)
class AppearanceVLMConfig:
    base_url: str; api_key: str; model: str
    timeout_connect: float=5; timeout_read: float=180; max_tokens: int=900; temperature: float=0.05

    @classmethod
    def from_env(cls):
        # 可单独配置视觉模型。文本日记可使用纯文本72B，因此本地配置允许用
        # appearance_model保留独立VL模型；URL和密钥默认仍复用DiaryConfig。
        try:
            from bomb_diary import DiaryConfig
            fallback=DiaryConfig.from_env()
        except Exception:
            fallback=None
        local={}
        config_path=Path(os.getenv("BOMBU_LLM_CONFIG_PATH", "diary/llm_config.json"))
        if config_path.exists():
            try:
                value=json.loads(config_path.read_text(encoding="utf-8"))
                if isinstance(value,dict):local=value
            except (OSError,ValueError,json.JSONDecodeError):
                pass
        url=(os.getenv("BOMBU_APPEARANCE_VLM_BASE_URL") or str(local.get("appearance_base_url", ""))
             or (fallback.base_url if fallback else "")).strip().rstrip("/")
        key=(os.getenv("BOMBU_APPEARANCE_VLM_API_KEY") or (fallback.api_key if fallback else "")).strip()
        model=(os.getenv("BOMBU_APPEARANCE_VLM_MODEL") or str(local.get("appearance_model", ""))
               or (fallback.model if fallback else "")).strip()
        if not url or not key or not model: return None
        return cls(url,key,model)


def _data_url(path):
    raw=Path(path).read_bytes()
    return "data:image/jpeg;base64,"+base64.b64encode(raw).decode("ascii")


def _extract_json(text):
    text=str(text or "").strip()
    fenced=re.search(r"```(?:json)?\s*(\{.*?\})\s*```",text,re.S)
    if fenced: text=fenced.group(1)
    else:
        start=text.find("{"); end=text.rfind("}")
        if start>=0 and end>start: text=text[start:end+1]
    return json.loads(text)


def sanitize_comparison(payload):
    """把模型输出收窄成日记可消费的高置信度、非敏感变化事实。"""
    result={"schema_version":1,"comparison_quality":str(payload.get("comparison_quality","unknown"))[:24],"changes":[]}
    if result["comparison_quality"] not in {"good","partial"}: return result
    for item in payload.get("changes") or []:
        if not isinstance(item,dict): continue
        category=str(item.get("category","")).strip()
        description=" ".join(str(item.get("description","")).strip().split())[:120]
        try: confidence=float(item.get("confidence",0))
        except (TypeError,ValueError): continue
        evidence=[x for x in item.get("evidence",[]) if x in {"face_detail","body"}]
        if (category not in MENTIONABLE_CATEGORIES or confidence<APPEARANCE_CHANGE_MIN_CONFIDENCE
                or not description or not evidence or FORBIDDEN_TEXT_RE.search(description)):
            continue
        result["changes"].append({"category":category,"description":description,
                                  "confidence":round(min(1.0,max(0.0,confidence)),3),"evidence":evidence})
    return result


def compare_encounters(previous, current, config, http_client=None):
    """调用OpenAI兼容的多模态接口；图片只用于本次外观比较，不进入普通日记Prompt。"""
    if config is None: return None
    try:
        import requests as requests_client
    except ImportError as exc: raise RuntimeError("外观比较缺少requests") from exc
    http_client=http_client or requests_client
    content=[{"type":"text","text":(
        "比较同一位已确认用户上次与本次会面的外观。只报告两张图中都清楚可见、能够排除光照、角度、"
        "遮挡和裁剪差异的变化。重点观察发型/发色、发卡发箍、帽子、眼镜、耳饰、衣服颜色与款式、鞋、"
        "包和明显配饰。禁止推断身份、性别、年龄、体重、肤色、健康、残疾、怀孕、种族、宗教、情绪或"
        "精神状态。看不清就不要输出变化。严格输出JSON：{\"comparison_quality\":\"good|partial|poor\","
        "\"changes\":[{\"category\":\"允许的英文类别\",\"description\":\"简短中文客观变化\","
        "\"confidence\":0到1,\"evidence\":[\"face_detail|body\"]}]}。不要输出Markdown。") }]
    for prefix,folder,manifest in (("上次",previous[0],previous[1]),("本次",current[0],current[1])):
        for kind,label in (("face_detail","头部细节"),("body","人体图")):
            meta=manifest.get(kind) or {}; file=meta.get("file")
            path=folder/file if file else None
            if path is not None and path.exists():
                content.append({"type":"text","text":f"{prefix}{label}"})
                content.append({"type":"image_url","image_url":{"url":_data_url(path)}})
    if len([x for x in content if x["type"]=="image_url"])<2: return None
    response=http_client.post(config.base_url+"/chat/completions",
        headers={"Authorization":"Bearer "+config.api_key,"Content-Type":"application/json"},
        json={"model":config.model,"messages":[{"role":"user","content":content}],
              "temperature":config.temperature,"max_tokens":config.max_tokens},
        timeout=(config.timeout_connect,config.timeout_read))
    if not 200<=response.status_code<300: raise RuntimeError(f"外观比较HTTP {response.status_code}")
    payload=response.json(); text=payload["choices"][0]["message"]["content"]
    return sanitize_comparison(_extract_json(text))


def appearance_changes_for_date(user_lib, date, config=None, http_client=None):
    """比较每位用户目标日期最新会面与其紧邻的上一次会面，并缓存结果。"""
    store=AppearanceStore(
        getattr(user_lib,"_appearances_dir","user_library/appearances"),
        enabled=(getattr(user_lib,"enabled",False) and APPEARANCE_MEMORY_ENABLED),
    )
    output=[]
    for user_id in getattr(user_lib,"users",{}):
        encounters=store.list_encounters(user_id)
        target_indexes=[i for i,(_,m) in enumerate(encounters) if m.get("date")==date]
        if not target_indexes: continue
        index=target_indexes[-1]
        if index==0: continue
        previous,current=encounters[index-1],encounters[index]
        cache=current[0]/"comparison.json"
        comparison=None
        if cache.exists():
            try: comparison=json.loads(cache.read_text(encoding="utf-8"))
            except (OSError,json.JSONDecodeError): comparison=None
        if comparison is None and config is not None:
            comparison=compare_encounters(previous,current,config,http_client)
            if comparison is not None:
                comparison.update({"user_id":user_id,"previous_encounter_id":previous[1]["encounter_id"],
                                   "current_encounter_id":current[1]["encounter_id"],"created_at":time.time()})
                _atomic_json(cache,comparison)
        if comparison and comparison.get("changes"):
            same_day=previous[1].get("date")==current[1].get("date")
            output.append({"display_label":user_lib.display_label(user_id) or "已识别用户",
                           "changes":comparison["changes"],
                           "previous_date":previous[1].get("date"),"current_date":current[1].get("date"),
                           "temporal_scope":"same_day" if same_day else "cross_day",
                           "temporal_instruction":("同一天内较早一次会面 vs 本次会面；必须明确说今天早些时候/刚才与这次，"
                                                   "不能概括成整天状态" if same_day else "上次见面 vs 今天"),
                           "current_started_at":float(current[1].get("started_at",0))})
    return output
