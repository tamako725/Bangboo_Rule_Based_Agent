"""长期用户画像管理工具：查看事实、候选线索，并提供可审计的单条删除入口。

画像中的正式事实来自用户明确说过的话；本工具会把证据和来源日期一起显示，方便人工
发现误记。删除事实不会改写历史文件，而是向facts.jsonl追加一条删除事件。

用法：
    python manage_user_profiles.py --show known01
    python manage_user_profiles.py --candidates known01
    python manage_user_profiles.py --delete-fact known01 fact_abcd1234 --yes
"""
import argparse
import json

import manage_user_library
import user_library
import user_profile


def _resolve(lib, target):
    user_id = manage_user_library.resolve_user_id(lib, target)
    if user_id is None:
        raise SystemExit(f"没找到用户'{target}'；可先运行 python manage_user_library.py --list。")
    return user_id


def show_facts(lib, store, target):
    user_id = _resolve(lib, target)
    facts = store.active_facts(user_id)
    print(f"{lib.display_label(user_id)} ({user_id}) 当前有{len(facts)}条长期事实：")
    for fact in sorted(facts, key=lambda item: item.get("source_timestamp", 0)):
        obj = json.dumps(fact.get("object"), ensure_ascii=False)
        print(f"  {fact['fact_id']}  [{fact.get('category')}] "
              f"{fact.get('predicate')}={obj}")
        print(f"      来源({fact.get('source_date')}): {fact.get('evidence')}")
        print(f"      敏感度={fact.get('sensitivity')}  日记使用={fact.get('diary_usage')}")


def show_candidates(lib, store, target):
    user_id = _resolve(lib, target)
    candidates = store.candidates(user_id)
    print(f"{lib.display_label(user_id)} ({user_id}) 有{len(candidates)}条待观察线索"
          "（不会用于日记）：")
    for item in candidates:
        print(f"  {item.get('candidate_id')}  [{item.get('category')}] "
              f"{item.get('description')}")
        print(f"      来源({item.get('source_date')}): {item.get('evidence')}")


def delete_fact(lib, store, target, fact_id, skip_confirm):
    user_id = _resolve(lib, target)
    fact = next((item for item in store.active_facts(user_id)
                 if item.get("fact_id") == fact_id), None)
    if fact is None:
        print(f"{fact_id}不是该用户的生效事实，没有修改。")
        return False
    if not skip_confirm:
        answer = input(f"确定删除事实‘{fact.get('predicate')}={fact.get('object')}’吗？"
                       "输入yes确认: ")
        if answer.strip().lower() != "yes":
            print("已取消，没有做任何改动。")
            return False
    if store.delete_fact(user_id, fact_id):
        print(f"已停用事实 {fact_id}；删除事件已写入审计账本。")
        return True
    return False


def main():
    parser = argparse.ArgumentParser(description="查看和管理邦布长期用户画像")
    parser.add_argument("--show", metavar="TARGET", help="显示用户当前生效的事实")
    parser.add_argument("--candidates", metavar="TARGET", help="显示不会进入日记的待观察线索")
    parser.add_argument("--delete-fact", nargs=2, metavar=("TARGET", "FACT_ID"),
                        help="停用一条画像事实")
    parser.add_argument("--yes", "-y", action="store_true", help="删除事实时跳过确认")
    args = parser.parse_args()
    if not (args.show or args.candidates or args.delete_fact):
        parser.error("请指定 --show、--candidates 或 --delete-fact")

    lib = user_library.UserLibrary(enabled=True)
    store = user_profile.UserProfileStore(lib._profiles_dir, enabled=True)
    if args.show:
        show_facts(lib, store, args.show)
    if args.candidates:
        show_candidates(lib, store, args.candidates)
    if args.delete_fact:
        delete_fact(lib, store, args.delete_fact[0], args.delete_fact[1], args.yes)


if __name__ == "__main__":
    main()
