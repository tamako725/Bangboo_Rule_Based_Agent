#!/usr/bin/env python3
import argparse,json,sys
from datetime import datetime
import user_library
from bomb_diary import *
def run(date=None,dry_run=False,overwrite=False):
    store=DiaryEventStore(); date=date or datetime.now(store.timezone).strftime("%Y-%m-%d")
    data=collect_daily_data(date,store,user_library.UserLibrary())
    if overwrite:
        data["current_diary"] = ""
    if not data["total_events"] and not data["total_interactions"]:
        print(f"{date}没有互动记录，不调用模型。",file=sys.stderr); return 2
    messages=build_diary_messages(date,data)
    if dry_run: print(json.dumps({"daily_data":data,"messages":messages},ensure_ascii=False,indent=2)); return 0
    config=DiaryConfig.from_env(); content=generate_diary(messages,config)
    print(f"日记已保存：{save_diary(date,content,overwrite=overwrite,model=config.model)}"); return 0
def main():
    p=argparse.ArgumentParser(); p.add_argument("--date"); p.add_argument("--dry-run",action="store_true"); p.add_argument("--overwrite",action="store_true"); a=p.parse_args()
    try:return run(a.date,a.dry_run,a.overwrite)
    except DiaryConfigError as e: print(f"配置错误：{e}",file=sys.stderr); return 3
    except DiaryError as e: print(f"生成失败：{e}",file=sys.stderr); return 4
if __name__=="__main__":raise SystemExit(main())
