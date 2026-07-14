import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

// FaceTimeline 是浏览器 ES module；以 data URL 导入同一份源码，避免把
// Node 的模块类型配置混入查看器构建，并直接校验真实运行时的数据定义。
const source = await readFile(new URL('../src/motion/FaceTimeline.js', import.meta.url), 'utf8');
const timeline = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);
const displaySource = await readFile(new URL('../src/motion/FaceDisplay.js', import.meta.url), 'utf8');

// attach() 在首次 poll 前就会绘制启动帧，必须引用重建后仍存在的原子帧。
assert.match(displaySource, /drawFrame\(FACE_ATOMIC_FRAMES\.normal_00\)/);
assert.doesNotMatch(displaySource, /FACE_ATOMIC_FRAMES\.idle_open/);

for (const category of ['normal', 'serious', 'happy', 'sad', 'sleepy', 'excited', 'dizzy']) {
    assert.equal(timeline.SOURCE_FACE_TIMELINES[category].length, 16, `${category} 必须完整保留原始 16 帧`);
}

// 保持 PNG 查看器原先的动作码 -> 表情类别语义；不能由通用“情绪猜测”改写。
assert.equal(timeline.timelineForAction('M1U0I0E0')[0], 'normal_00');
assert.equal(timeline.timelineForAction('M2U0I1E1')[0], 'excited_00');
assert.equal(timeline.timelineForAction('M3U1I0E0')[0], 'sad_00');
assert.deepEqual(timeline.timelineForAction('M4U0I0E0'), [
    'sleepy_07', 'sleepy_08', 'sleepy_09', 'sleepy_10',
    'sleepy_11', 'sleepy_12', 'sleepy_13', 'sleepy_14',
], '睡觉只循环 sleepy 07–14 帧');
assert.deepEqual(timeline.timelineForAction('M4U0I1E0'), timeline.SLEEPY_HALF_AWAKE_TIMELINE,
    '半梦半醒必须播放 sleepy 00–15 全序列');
assert.equal(timeline.timelineForAction('SAFETY_OVERRIDE')[0], 'dizzy_00');

for (const [action, frames] of Object.entries(timeline.ACTION_FACE_TIMELINES)) {
    assert.doesNotThrow(() => timeline.assertTransitionOrder(frames, action), `${action} 不可引用缺失原子帧`);
}

// happy 的弧位于屏幕下方且向上拱，sad/serious 则是向下的 U 形；
// 这两个方向必须随每帧的尺寸覆写一起保留，不能回退为默认弧。
assert.equal(timeline.FACE_ATOMIC_FRAMES.happy_03.eyes[0].geometry.startDeg, 200);
assert.equal(timeline.FACE_ATOMIC_FRAMES.happy_03.eyes[0].geometry.endDeg, 340);
assert.equal(timeline.FACE_ATOMIC_FRAMES.happy_05.eyes[0].geometry.startDeg, 200);
assert.equal(timeline.FACE_ATOMIC_FRAMES.happy_05.eyes[0].geometry.endDeg, 340);
assert.equal(timeline.FACE_ATOMIC_FRAMES.sad_04.eyes[0].geometry.startDeg, 20);
assert.equal(timeline.FACE_ATOMIC_FRAMES.sad_04.eyes[0].geometry.endDeg, 160);

const closed = timeline.frameFaceAt('M1U0I1E0', { phase: 'single', frame_count: 142, frame: 33 });
assert.equal(closed?.key, 'sleepy_07');
assert.equal(closed.frame.eyes.length, 2);
assert.equal(closed.frame.eyes[0].mirror, false, '闭眼左条不可被镜像后二次翻转');
assert.equal(closed.frame.eyes[1].mirror, false, '闭眼右条不可被镜像');
assert.ok(closed.frame.eyes[0].rotationDeg < 0 && closed.frame.eyes[1].rotationDeg > 0,
    '闭眼两条必须具有相反的屏幕倾角');
assert.equal(Math.abs(closed.frame.eyes[0].x), Math.abs(closed.frame.eyes[1].x), '闭眼条必须左右等距');
assert.equal(Math.abs(closed.frame.eyes[0].rotationDeg), Math.abs(closed.frame.eyes[1].rotationDeg), '闭眼条必须等角镜像');

assert.equal(timeline.frameFaceAt('M1U0I1E0', { phase: 'single', frame_count: 142, frame: 0 })?.key, 'dizzy_00');
assert.equal(timeline.frameFaceAt('M1U0I1E0', { phase: 'single', frame_count: 142, frame: 3 })?.key, 'dizzy_03');
assert.equal(timeline.frameFaceAt('M1U0I1E0', { phase: 'single', frame_count: 142, frame: 4 })?.key, 'dizzy_00');
assert.equal(timeline.frameFaceAt('M1U0I1E0', { phase: 'single', frame_count: 142, frame: 40 })?.key, 'sleepy_14');
assert.equal(timeline.frameFaceAt('M1U0I1E0', { phase: 'single', frame_count: 142, frame: 41 })?.key, 'sleepy_07');
assert.equal(timeline.frameFaceAt('M1U0I1E0', { phase: 'single', frame_count: 142, frame: 52 })?.key, 'dizzy_00');

console.log('face timeline source-sequence checks passed');
