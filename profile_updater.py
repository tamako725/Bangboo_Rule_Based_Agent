"""独立长期画像消费者：使用自己的逐日游标，不依赖日记按钮。"""
from datetime import datetime
import json,os,tempfile,threading,time
from pathlib import Path
from bomb_diary import DiaryConfig,DiaryEventStore,validate_date
import user_library,user_profile

PROFILE_STATE_FILE="profile_consumer_state.json"
_UPDATE_LOCK=threading.Lock()

def _state_path(base_dir):return Path(base_dir)/PROFILE_STATE_FILE
def _read_state(base_dir):
    path=_state_path(base_dir)
    if not path.exists():return {"schema_version":1,"cursors":{}}
    try:
        value=json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value,dict) or not isinstance(value.get("cursors"),dict):raise ValueError
        return value
    except (OSError,ValueError,json.JSONDecodeError):return {"schema_version":1,"cursors":{}}
def _write_state(base_dir,state):
    path=_state_path(base_dir);path.parent.mkdir(parents=True,exist_ok=True);temp=None
    try:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=path.parent,prefix=f".{path.name}.",suffix=".tmp",delete=False) as out:
            temp=out.name;json.dump(state,out,ensure_ascii=False,indent=2);out.flush();os.fsync(out.fileno())
        os.replace(temp,path)
    except OSError:
        if temp:
            try:os.unlink(temp)
            except OSError:pass
        raise
def profile_source_cursor(base_dir,date):
    validate_date(date);value=_read_state(base_dir).get("cursors",{}).get(date)
    try:return float(value)
    except (TypeError,ValueError):return None
def update_date(date=None,store=None,lib=None,config=None,http_client=None,force=False,now=None):
    store=store or DiaryEventStore();date=date or datetime.now(store.timezone).strftime("%Y-%m-%d");validate_date(date)
    lib=lib or user_library.UserLibrary();profile_store=user_profile.UserProfileStore(lib._profiles_dir,enabled=(lib.enabled and user_profile.PROFILE_MEMORY_ENABLED))
    if not profile_store.enabled:return {"status":"disabled","facts_added":0,"candidates_added":0}
    with _UPDATE_LOCK:
        interactions,_=store.read_interactions(date);cursor=profile_source_cursor(store.base_dir,date)
        pending=[x for x in interactions if cursor is None or float(x["timestamp"])>cursor]
        if not pending:return {"status":"up_to_date","facts_added":0,"candidates_added":0}
        last_stamp=max(float(x["timestamp"]) for x in pending)
        # ASR线程会把最后一句保留在后续快照中。跨游标延续的相同文本不是新发言，
        # 在送入画像模型前清空；真正说了另一句话后仍会正常进入下一批。
        previous_text=""
        consumed=[x for x in interactions if cursor is not None and float(x["timestamp"])<=cursor]
        for old in reversed(consumed):
            previous_text=str((old.get("audio") or {}).get("asr_text") or "").strip()
            if previous_text:break
        prepared=[]
        for item in pending:
            copy=dict(item);audio=dict(copy.get("audio") or {});text=str(audio.get("asr_text") or "").strip()
            if text and text==previous_text:audio.pop("asr_text",None)
            elif text:previous_text=text
            copy["audio"]=audio;prepared.append(copy)
        pending=prepared
        asr=[x for x in pending if str((x.get("audio") or {}).get("asr_text") or "").strip()]
        result={"status":"no_asr","facts_added":0,"candidates_added":0}
        if asr:
            config=config or user_profile.ProfileExtractionConfig.from_diary_config(DiaryConfig.from_env())
            result=user_profile.update_profiles_from_daily_data({"date":date,"_profile_source_interactions":pending},lib,profile_store,config,http_client)
        state=_read_state(store.base_dir);state.setdefault("cursors",{})[date]=last_stamp;state["updated_at"]=time.time();_write_state(store.base_dir,state)
        return result
def update_pending_dates(store=None,force=False):
    store=store or DiaryEventStore();folder=store.base_dir/"interactions";results={}
    if not folder.exists():return results
    for path in sorted(folder.glob("????-??-??.jsonl")):results[path.stem]=update_date(path.stem,store=store,force=force)
    return results
class ProfileUpdateWorker:
    def __init__(self,interval=1.0,status_callback=None):self.interval=float(interval);self.status_callback=status_callback;self.stop_event=threading.Event();self.thread=None;self.last_error=""
    def _status(self,status,error=""):
        if self.status_callback:self.status_callback(status,error)
    def _run(self):
        while not self.stop_event.is_set():
            try:
                update_pending_dates();self.last_error="";self._status("已同步")
            except Exception as exc:
                self.last_error=f"{type(exc).__name__}: {exc}";self._status("更新失败",self.last_error)
            self.stop_event.wait(self.interval)
    def start(self):
        if self.thread and self.thread.is_alive():return
        self.thread=threading.Thread(target=self._run,name="profile-updater",daemon=True);self.thread.start()
    def stop(self,flush=True):
        self.stop_event.set()
        if self.thread:self.thread.join(timeout=min(10.0,self.interval+1))
        if flush:
            try:update_pending_dates(force=True)
            except Exception as exc:
                self.last_error=f"{type(exc).__name__}: {exc}";self._status("更新失败",self.last_error)
