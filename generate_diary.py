#!/usr/bin/env python3
import argparse,json,sys
from datetime import datetime
import user_library
import appearance_memory
import diary_lore
import user_profile
import profile_updater
from bomb_diary import *
def run(date=None,dry_run=False,overwrite=False):
    store=DiaryEventStore(); date=date or datetime.now(store.timezone).strftime("%Y-%m-%d")
    lib=user_library.UserLibrary()
    data=collect_daily_data(date,store,lib)
    config=None if dry_run else DiaryConfig.from_env()

    # 画像由独立后台消费者更新；日记这里只读取已形成的画像。
    profile_store=user_profile.UserProfileStore(
        lib._profiles_dir, enabled=(lib.enabled and user_profile.PROFILE_MEMORY_ENABLED))
    # 日记只拿与本轮话题相关的少量有效事实，不拿整份画像。敏感关系必须在当前ASR再次
    # 命中人物名/关系词时才会被检索，避免无关日记突然翻出恋爱史。
    query_by_user={}
    for item in data.get("interaction_timeline") or []:
        uid=(item.get("user") or {}).get("user_id")
        text=str((item.get("audio") or {}).get("asr_text") or "").strip()
        if uid and text:query_by_user.setdefault(uid,[]).append(text)
    data["relevant_profile_memories"]=[]
    for uid,texts in query_by_user.items():
        memories=profile_store.relevant_memories(uid," ".join(texts))
        if memories:data["relevant_profile_memories"].append({
            "display_label":lib.display_label(uid) or "已识别用户","memories":memories})

    appearance_config = None if dry_run else appearance_memory.AppearanceVLMConfig.from_env()
    try:
        data["appearance_changes"] = appearance_memory.appearance_changes_for_date(
            lib, date, config=appearance_config)
        # 外观变化属于“本次会面”的事实，也必须服从同一个消费游标；否则同一份缓存
        # 会在当天每次追加日记时反复出现。会面开始时间早于/等于游标即视为已消费。
        cursor = data.get("source_cursor")
        if cursor is not None:
            data["appearance_changes"] = [
                item for item in data["appearance_changes"]
                if float(item.get("current_started_at", 0)) > float(cursor)
            ]
    except Exception as exc:
        # 外观变化是增强信息，不应因视觉API暂时失败而阻止整篇日记生成；失败时明确
        # 降级为空列表，模型自然不会写“换了什么”。缓存成功后dry-run也能看到结果。
        print(f"外观变化比较失败，本次日记将忽略该信息：{exc}", file=sys.stderr)
        data["appearance_changes"] = []
    # 世界观知识和范例只根据本轮结构化事实做本地检索；它们帮助模型决定“怎么理解/怎么写”，
    # 不是今天发生的事实。检索失败安全降级为空，不影响日记主链路。
    data.update(diary_lore.retrieve_diary_knowledge(data))
    if overwrite:
        data["current_diary"] = ""
    if not data["total_events"] and not data["total_interactions"]:
        print(f"{date}没有互动记录，不调用模型。",file=sys.stderr); return 2
    messages=build_diary_messages(date,data)
    if dry_run: print(json.dumps({"daily_data":data,"messages":messages,
        "local_no_appendable_gate":diary_lore.should_skip_incremental_generation(data)},ensure_ascii=False,indent=2)); return 0
    if diary_lore.should_skip_incremental_generation(data):
        # Prompt中的NO_APPENDABLE_CONTENT只是软约束；真实32B模型在稳定快照上仍会编造
        # 时间、灯光和意图。这里用结构化字段做硬门控，根本不发网络请求。
        content=None
    else:
        content=generate_diary(messages,config,current_diary=data.get("current_diary", ""))
    source_until=data.get("last_source_timestamp")
    if content is None:
        target=advance_diary_cursor(date,source_until,model=config.model)
        print(f"{date}本轮没有值得追加的内容，已推进消费游标。")
    else:
        target=save_diary(date,content,overwrite=overwrite,model=config.model,source_until=source_until)
    if source_until is not None:
        try:
            cleanup_until=source_until
            if profile_store.enabled:
                profile_until=profile_updater.profile_source_cursor(store.base_dir,date)
                cleanup_until=(None if profile_until is None else min(float(source_until),profile_until))
            if cleanup_until is None:
                print("画像尚未消费本轮ASR，原始日志暂不清理。")
                deleted_events=deleted_interactions=0
            else:
                deleted_events,deleted_interactions=store.delete_consumed_through(date,cleanup_until)
            print(f"已清理本次日记消费的数据：事件{deleted_events}条，交互{deleted_interactions}条")
        except DiaryError as exc:
            # 日记已经原子保存成功，清理失败不能把状态谎报成“生成失败”；保留日志只会
            # 占空间，source_until游标仍会阻止下次重复消费，可稍后再次清理。
            print(f"日记已保存，但清理已消费日志失败：{exc}",file=sys.stderr)
    if content is not None: print(f"日记已保存：{target}")
    return 0
def main():
    p=argparse.ArgumentParser(); p.add_argument("--date"); p.add_argument("--dry-run",action="store_true"); p.add_argument("--overwrite",action="store_true"); a=p.parse_args()
    try:return run(a.date,a.dry_run,a.overwrite)
    except DiaryConfigError as e: print(f"配置错误：{e}",file=sys.stderr); return 3
    except DiaryError as e: print(f"生成失败：{e}",file=sys.stderr); return 4
if __name__=="__main__":raise SystemExit(main())
