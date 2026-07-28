#!/usr/bin/env python3
"""独立画像消费者进程；只读结构化交互日志，不参与网页、视觉或ASR推理。"""
import os
from pathlib import Path
import signal
import sys
import time

ROOT=Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
os.chdir(ROOT)
import profile_updater

_STOP=False
def _stop(_signum,_frame):
    global _STOP;_STOP=True

def _read_appended(path,offset):
    try:
        size=path.stat().st_size
        if size<offset:offset=0
        with path.open("rb") as src:
            src.seek(offset);data=src.read();new_offset=src.tell()
        return data.decode("utf-8",errors="ignore").splitlines(),new_offset
    except OSError:return [],offset

def main():
    import json
    signal.signal(signal.SIGTERM,_stop);signal.signal(signal.SIGINT,_stop)
    try:os.nice(10)
    except OSError:pass
    print("[ProfileWorker] 独立画像消费者已启动",flush=True)
    # 启动时消费停机期间的积压；之后只尾读新增JSONL，不每秒重扫整份日志。
    retry_dates=set();last_error={};offsets={};last_asr={}
    try:profile_updater.update_pending_dates()
    except Exception as exc:print(f"[ProfileWorker] 启动积压更新失败：{type(exc).__name__}: {exc}",file=sys.stderr,flush=True)
    interactions=ROOT/"diary"/"interactions"
    if interactions.exists():
        for path in interactions.glob("????-??-??.jsonl"):offsets[path.stem]=path.stat().st_size
    while not _STOP:
        triggered=set(retry_dates)
        if interactions.exists():
            for path in interactions.glob("????-??-??.jsonl"):
                date=path.stem;lines,new_offset=_read_appended(path,offsets.get(date,0));offsets[date]=new_offset
                for line in lines:
                    try:row=json.loads(line);text=str((row.get("audio") or {}).get("asr_text") or "").strip()
                    except (ValueError,TypeError,json.JSONDecodeError):continue
                    if not text:last_asr[date]=""
                    elif text!=last_asr.get(date,""):
                        last_asr[date]=text;triggered.add(date)
        for date in sorted(triggered):
            try:
                profile_updater.update_date(date)
                retry_dates.discard(date)
                if date in last_error:print(f"[ProfileWorker] {date}更新已恢复",flush=True);last_error.pop(date,None)
            except Exception as exc:
                error=f"{type(exc).__name__}: {exc}";retry_dates.add(date)
                if last_error.get(date)!=error:print(f"[ProfileWorker] {date}更新失败：{error}",file=sys.stderr,flush=True)
                last_error[date]=error
        deadline=time.monotonic()+(5.0 if retry_dates else .5)
        while not _STOP and time.monotonic()<deadline:time.sleep(min(.1,deadline-time.monotonic()))
    try:profile_updater.update_pending_dates(force=True)
    except Exception as exc:print(f"[ProfileWorker] 退出前刷新失败：{type(exc).__name__}: {exc}",file=sys.stderr,flush=True)
    print("[ProfileWorker] 已退出",flush=True)

if __name__=="__main__":main()
