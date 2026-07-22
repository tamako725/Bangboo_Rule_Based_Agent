"""
测试脚本：验证 user_library.py 的 UserLibrary(20人库/匹配/LRU淘汰/持久化) 和
EnrollmentTracker("连续30s主用户 + 期间进过M2"才够格注册) 逻辑(assert式，失败会抛异常)。

user_library.py只依赖cv2/numpy(不依赖mediapipe/deepface/ultralytics)，不需要
像test_primary_user_tracker.py那样对重依赖打桩，可以直接import。
"""

import json
import os
import shutil
import tempfile

import numpy as np

import user_library
from user_library import UserLibrary, EnrollmentTracker


def make_embedding(seed, dim=8):
    rng = np.random.RandomState(seed)
    v = rng.normal(size=dim)
    return v.tolist()


def near(embedding, noise_scale=0.01, seed=0):
    rng = np.random.RandomState(seed)
    v = np.asarray(embedding) + rng.normal(scale=noise_scale, size=len(embedding))
    return v.tolist()


tmp_dir = tempfile.mkdtemp(prefix="bombu_user_library_test_")
index_path = os.path.join(tmp_dir, "index.json")
photos_dir = os.path.join(tmp_dir, "photos")

try:
    print("=" * 60)
    print("测试1：FACE_ID_ENABLED=False(或enabled=False) 时全部操作短路成空操作")
    print("=" * 60)
    lib_disabled = UserLibrary(enabled=False, index_path=index_path, photos_dir=photos_dir)
    emb = make_embedding(1)
    user_id = lib_disabled.enroll(emb, None, now=100.0)
    assert user_id is None, "测试1失败：禁用状态下enroll不应该真的注册"
    assert lib_disabled.size() == 0, "测试1失败：禁用状态下库应该保持为空"
    matched, distance = lib_disabled.match(emb)
    assert matched is None and distance is None, "测试1失败：禁用状态下match应该直接返回(None, None)"
    assert not os.path.exists(index_path), "测试1失败：禁用状态下不应该产生任何文件IO"
    print("测试1通过：禁用状态下UserLibrary完全不产生副作用")

    print()
    print("=" * 60)
    print("测试2：注册一个用户后，相近的embedding能匹配上，差异很大的embedding匹配不上")
    print("=" * 60)
    lib = UserLibrary(enabled=True, index_path=index_path, photos_dir=photos_dir)
    base_emb = make_embedding(42)
    user_id = lib.enroll(base_emb, None, now=100.0)
    assert user_id is not None, "测试2失败：启用状态下enroll应该成功注册"
    assert lib.size() == 1, "测试2失败：库内应该有1个用户"

    close_emb = near(base_emb, noise_scale=0.01, seed=1)
    matched_id, dist = lib.match(close_emb)
    assert matched_id == user_id, f"测试2失败：相近的embedding应该匹配上同一个用户，实际匹配到{matched_id}(distance={dist})"

    far_emb = make_embedding(9999)
    matched_id2, dist2 = lib.match(far_emb)
    assert matched_id2 is None, f"测试2失败：差异很大的embedding不应该匹配上任何用户(distance={dist2})"
    print(f"测试2通过：近距离匹配成功(distance={dist:.4f})，远距离正确拒绝(distance={dist2:.4f})")

    print()
    print("=" * 60)
    print("测试3：持久化 —— 重新构造UserLibrary指向同一个路径，能读回刚才注册的用户")
    print("=" * 60)
    lib_reloaded = UserLibrary(enabled=True, index_path=index_path, photos_dir=photos_dir)
    assert lib_reloaded.size() == 1, "测试3失败：重新加载后应该能看到之前注册的用户"
    matched_id3, _ = lib_reloaded.match(close_emb)
    assert matched_id3 == user_id, "测试3失败：重新加载后应该还能匹配上同一个用户"
    print("测试3通过：索引文件持久化/重新加载正常")

    print()
    print("=" * 60)
    print("测试4：LRU淘汰 —— 库满20人后再注册一个，应该淘汰last_interaction_at最久远的那个")
    print("=" * 60)
    lib4 = UserLibrary(enabled=True,
                        index_path=os.path.join(tmp_dir, "index4.json"),
                        photos_dir=os.path.join(tmp_dir, "photos4"))
    user_ids = []
    for i in range(user_library.MAX_LIBRARY_SIZE):
        uid = lib4.enroll(make_embedding(i), None, now=float(i))  # now依次递增，i=0最久远
        user_ids.append(uid)
    assert lib4.size() == user_library.MAX_LIBRARY_SIZE, "测试4失败：应该刚好装满20人"

    oldest_user_id = user_ids[0]  # now=0.0，最久远
    newcomer_id = lib4.enroll(make_embedding(999), None, now=1000.0)
    assert lib4.size() == user_library.MAX_LIBRARY_SIZE, "测试4失败：淘汰后库内人数应该还是20"
    assert oldest_user_id not in lib4.users, "测试4失败：应该淘汰last_interaction_at最久远的用户"
    assert newcomer_id in lib4.users, "测试4失败：新用户应该注册成功"
    print(f"测试4通过：淘汰了最久远的{oldest_user_id}，新用户{newcomer_id}注册成功")

    print()
    print("=" * 60)
    print("测试5：touch()更新last_interaction_at后，该用户不再是最久远的，不会被优先淘汰")
    print("=" * 60)
    # 找一个此刻仍在库里、非newcomer的用户，把它touch成最新，验证淘汰顺序随之改变
    survivor_id = user_ids[1]
    assert survivor_id in lib4.users, "前置条件：user_ids[1]这时应该还在库里"
    lib4.touch(survivor_id, now=2000.0)
    another_id = lib4.enroll(make_embedding(1000), None, now=1001.0)  # 库又满了，触发一次淘汰
    # 这次应该淘汰"此刻last_interaction_at最小"的那个，而不是刚被touch成2000.0的survivor_id
    assert survivor_id in lib4.users, "测试5失败：touch过的用户不应该被优先淘汰"
    print(f"测试5通过：touch()正确影响了LRU淘汰顺序，{survivor_id}被保留")

    print()
    print("=" * 60)
    print("测试6：EnrollmentTracker —— 30s主用户但从没进过M2，不应该触发注册")
    print("=" * 60)
    tracker = EnrollmentTracker()
    now = 5000.0
    tracker.update(identity_version=1, primary_user_detected=True, m_channel="M1", now=now)
    now += user_library.ENROLLMENT_MIN_PRIMARY_SECONDS + 1.0
    tracker.update(identity_version=1, primary_user_detected=True, m_channel="M1", now=now)
    assert tracker.should_attempt_enrollment(now) is False, "测试6失败：从没进过M2不应该够格注册"
    print("测试6通过：满30s但没进过M2，正确拒绝注册")

    print()
    print("=" * 60)
    print("测试7：EnrollmentTracker —— 30s主用户 + 期间进过M2 -> 够格注册；同session不重复触发")
    print("=" * 60)
    tracker2 = EnrollmentTracker()
    now2 = 6000.0
    tracker2.update(identity_version=2, primary_user_detected=True, m_channel="M1", now=now2)
    now2 += 5.0
    tracker2.update(identity_version=2, primary_user_detected=True, m_channel="M2", now=now2)  # 期间进过一次M2
    now2 += 5.0
    tracker2.update(identity_version=2, primary_user_detected=True, m_channel="M1", now=now2)  # M2结束，回到M1
    assert tracker2.should_attempt_enrollment(now2) is False, "测试7失败：还没满30s，不应该够格"

    now2 = 6000.0 + user_library.ENROLLMENT_MIN_PRIMARY_SECONDS + 1.0
    tracker2.update(identity_version=2, primary_user_detected=True, m_channel="M1", now=now2)
    assert tracker2.should_attempt_enrollment(now2) is True, "测试7失败：满30s且期间进过M2，应该够格注册"

    tracker2.mark_decided()
    assert tracker2.should_attempt_enrollment(now2 + 1.0) is False, "测试7失败：同一session标记决定后不应该重复触发"
    print("测试7通过：30s+M2门槛判定正确，且同session不重复触发")

    print()
    print("=" * 60)
    print("测试8：EnrollmentTracker —— identity_version变化(换了个人)应该重新计时")
    print("=" * 60)
    tracker3 = EnrollmentTracker()
    now3 = 7000.0
    tracker3.update(identity_version=3, primary_user_detected=True, m_channel="M2", now=now3)
    now3 += user_library.ENROLLMENT_MIN_PRIMARY_SECONDS + 1.0
    # 换了新的人(identity_version=4)，即使M_channel还是M2，也不应该沿用旧计时
    tracker3.update(identity_version=4, primary_user_detected=True, m_channel="M2", now=now3)
    assert tracker3.should_attempt_enrollment(now3) is False, "测试8失败：换人后应该重新计时，不能立刻够格"
    print("测试8通过：identity_version变化后正确重新计时")

    print()
    print("=" * 60)
    print("测试9：EnrollmentTracker —— 主用户丢失(primary_user_detected=False)应该清空计时")
    print("=" * 60)
    tracker4 = EnrollmentTracker()
    now4 = 8000.0
    tracker4.update(identity_version=5, primary_user_detected=True, m_channel="M2", now=now4)
    now4 += 5.0
    tracker4.update(identity_version=5, primary_user_detected=False, m_channel="M4", now=now4)  # 人走丢了
    now4 += user_library.ENROLLMENT_MIN_PRIMARY_SECONDS + 1.0
    # 同一个identity_version(实际场景中丢失后identity_version大多会变，这里刻意保持不变
    # 也要验证一旦detected=False过，之前攒的时长/M2记录不能继续累积)
    tracker4.update(identity_version=5, primary_user_detected=True, m_channel="M1", now=now4)
    assert tracker4.should_attempt_enrollment(now4) is False, "测试9失败：中途丢失过，计时应该被清空重来"
    print("测试9通过：主用户中途丢失会清空之前攒的时长/M2记录")

    print()
    print("=" * 60)
    print("测试10：remove_user() 人工删除出口")
    print("=" * 60)
    lib5 = UserLibrary(enabled=True,
                        index_path=os.path.join(tmp_dir, "index5.json"),
                        photos_dir=os.path.join(tmp_dir, "photos5"))
    uid5 = lib5.enroll(make_embedding(5), None, now=1.0)
    assert lib5.remove_user(uid5) is True, "测试10失败：删除已存在用户应该返回True"
    assert lib5.size() == 0, "测试10失败：删除后库应该为空"
    assert lib5.remove_user(uid5) is False, "测试10失败：删除不存在的用户应该返回False"
    print("测试10通过：remove_user()人工删除出口工作正常")

    print()
    print("=" * 60)
    print("测试11：display_label() 按注册顺序分配known01~known20，淘汰后槽位被下一个新用户复用")
    print("=" * 60)
    lib6 = UserLibrary(enabled=True,
                        index_path=os.path.join(tmp_dir, "index6.json"),
                        photos_dir=os.path.join(tmp_dir, "photos6"))
    ids6 = [lib6.enroll(make_embedding(200 + i), None, now=float(i)) for i in range(3)]
    assert lib6.display_label(ids6[0]) == "known01", "测试11失败：第1个注册的用户应该是known01"
    assert lib6.display_label(ids6[1]) == "known02", "测试11失败：第2个注册的用户应该是known02"
    assert lib6.display_label(ids6[2]) == "known03", "测试11失败：第3个注册的用户应该是known03"

    lib6.remove_user(ids6[1])  # 手动删除known02，模拟槽位被腾出来(淘汰同理会腾出槽位)
    new_id6 = lib6.enroll(make_embedding(999), None, now=100.0)
    assert lib6.display_label(new_id6) == "known02", (
        "测试11失败：空出来的known02应该被下一个新用户复用，而不是继续往后排到known04"
    )
    print("测试11通过：known标签按注册顺序分配，淘汰/删除后正确复用空出的编号")

    print()
    print("=" * 60)
    print("测试12：懒迁移 —— 旧版index.json没有slot字段时，按created_at顺序自动补上")
    print("=" * 60)
    legacy_index_path = os.path.join(tmp_dir, "legacy_index.json")
    legacy_photos_dir = os.path.join(tmp_dir, "legacy_photos")
    os.makedirs(legacy_photos_dir, exist_ok=True)
    legacy_payload = {
        "users": {
            "user_old_b": {"embeddings": [make_embedding(1)], "created_at": 20.0,
                            "last_interaction_at": 20.0, "photo_path": None},
            "user_old_a": {"embeddings": [make_embedding(2)], "created_at": 10.0,
                            "last_interaction_at": 10.0, "photo_path": None},
        }
    }
    with open(legacy_index_path, "w") as f:
        json.dump(legacy_payload, f)

    lib7 = UserLibrary(enabled=True, index_path=legacy_index_path, photos_dir=legacy_photos_dir)
    assert lib7.display_label("user_old_a") == "known01", (
        "测试12失败：created_at更早(10.0)的旧用户应该分到known01"
    )
    assert lib7.display_label("user_old_b") == "known02", (
        "测试12失败：created_at更晚(20.0)的旧用户应该分到known02"
    )
    print("测试12通过：旧版index.json加载时按created_at顺序自动补上了slot")

    print()
    print("=" * 60)
    print("全部user_library测试通过")
    print("=" * 60)
finally:
    shutil.rmtree(tmp_dir, ignore_errors=True)
