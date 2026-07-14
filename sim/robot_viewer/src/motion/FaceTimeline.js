// 邦布程序化表情库。
//
// 编辑方式：
// 1. 在 FACE_PRIMITIVES 定义新的基础图元；
// 2. 用 eyePair() 在 FACE_ATOMIC_FRAMES 组合左右眼（可单独调整位置、旋转、缩放）；
// 3. 在 ACTION_FACE_TIMELINES 为动作码按顺序排入原子帧。
//
// 原子帧的 durationMs 决定默认停留时间；动作时间线可写
// { frame: 'frame_name', durationMs: 80 } 覆盖该时长。

// 原始表情帧的工作分辨率为 640 × 262。所有图元坐标均以此为基准，
// 不能仅放大画布，否则眼睛会按比例缩小、显示成两条细短亮线。
export const FACE_CANVAS = Object.freeze({ width: 640, height: 262, color: '#b7fc3c' });

export const FACE_PRIMITIVES = Object.freeze({
    // normal/frame_00.png：外径约 164 px、内径约 104 px。
    ring: Object.freeze({ kind: 'ring', radius: 67, lineWidth: 30 }),
    smileArc: Object.freeze({ kind: 'arc', radius: 76, lineWidth: 30, startDeg: 20, endDeg: 160 }),
    frownArc: Object.freeze({ kind: 'arc', radius: 76, lineWidth: 30, startDeg: 200, endDeg: 340 }),
    // M1U0I1E0 闭眼参考帧：每只眼约 140 px 宽、30 px 高。
    bar: Object.freeze({ kind: 'bar', width: 140, height: 30 }),
    chevron: Object.freeze({ kind: 'chevron', width: 105, height: 105, lineWidth: 40 }),
    cross: Object.freeze({ kind: 'cross', width: 122, height: 38 }),
});

const freezeEye = (eye) => Object.freeze({ x: 0, y: 0, rotationDeg: 0, scale: 1, mirror: false, ...eye });

/**
 * A mirrored eye pair. `left` and `right` can override x/y/rotationDeg/scale.
 * The left eye mirrors the primitive by default, which turns one chevron into < >.
 */
export function eyePair(primitive, options = {}) {
    // 原 PNG 中左右眼中心约为 (192, 131) 与 (448, 131)。
    const { x = 128, y = 0, rotationDeg = 0, scale = 1, left = {}, right = {} } = options;
    return Object.freeze([
        freezeEye({ primitive, x: -x, y, rotationDeg, scale, mirror: true, ...left }),
        freezeEye({ primitive, x, y, rotationDeg, scale, ...right }),
    ]);
}

const atomicFrame = (durationMs, eyes, metadata = {}) => Object.freeze({
    durationMs,
    eyes: Object.freeze(eyes),
    role: 'key',                 // key: 可停留的关键表情；transition: 只能在过渡序列中播放
    transition: null,
    sequenceIndex: null,
    ...metadata,
});
const transitionFrame = (durationMs, eyes, transition, sequenceIndex) => atomicFrame(durationMs, eyes, {
    role: 'transition', transition, sequenceIndex,
});

// 原子帧：每一项都是可被任意动作时间线复用、重排或单独改造的最小表情单位。
export const FACE_ATOMIC_FRAMES = Object.freeze({
    idle_open: atomicFrame(1200, eyePair('ring')),
    blink_narrow_in: transitionFrame(70, eyePair('chevron', { scale: 0.48 }), 'blink', 1),
    blink_closed: transitionFrame(95, eyePair('bar', { scale: 0.82 }), 'blink', 2),
    blink_narrow_out: transitionFrame(70, eyePair('chevron', { scale: 0.48 }), 'blink', 3),
    curious_open: atomicFrame(650, eyePair('ring', { left: { y: -16, rotationDeg: -8 }, right: { y: 16, rotationDeg: 8 } })),
    happy_arc: atomicFrame(700, eyePair('smileArc', { y: -12 })),
    happy_lid_in: transitionFrame(70, eyePair('smileArc', { y: 2, scale: 0.72 }), 'happy_blink', 1),
    happy_blink_closed: transitionFrame(90, eyePair('bar', { y: 14, scale: 0.70 }), 'happy_blink', 2),
    happy_lid_out: transitionFrame(70, eyePair('smileArc', { y: 2, scale: 0.72 }), 'happy_blink', 3),
    wary_lid: atomicFrame(700, eyePair('frownArc', { y: 8 })),
    wary_narrow_in: transitionFrame(70, eyePair('chevron', { scale: 0.56, rotationDeg: 8 }), 'wary_blink', 1),
    wary_blink_closed: transitionFrame(90, eyePair('bar', { scale: 0.72, rotationDeg: 4 }), 'wary_blink', 2),
    wary_narrow_out: transitionFrame(70, eyePair('chevron', { scale: 0.56, rotationDeg: 8 }), 'wary_blink', 3),
    sleepy_bar: atomicFrame(1000, eyePair('bar', { rotationDeg: 2, left: { rotationDeg: -2 } })),
    sleepy_lift_in: transitionFrame(100, eyePair('smileArc', { y: 24, scale: 0.38 }), 'sleep_peek', 1),
    sleepy_peek: transitionFrame(220, eyePair('smileArc', { y: 20, scale: 0.62 }), 'sleep_peek', 2),
    sleepy_lift_out: transitionFrame(100, eyePair('smileArc', { y: 24, scale: 0.38 }), 'sleep_peek', 3),
    shy_chevron: atomicFrame(600, eyePair('chevron', { y: 12, scale: 0.82, left: { y: 30 }, right: { y: -6 } })),
    shy_flash_in: transitionFrame(55, eyePair('chevron', { y: 12, scale: 0.58, left: { y: 24 }, right: { y: 0 } }), 'shy_flash', 1),
    blank: transitionFrame(80, [], 'shy_flash', 2),
    shy_flash_out: transitionFrame(55, eyePair('chevron', { y: 12, scale: 0.58, left: { y: 24 }, right: { y: 0 } }), 'shy_flash', 3),
    sad_arc: atomicFrame(750, eyePair('frownArc', { y: 8, scale: 0.9 })),
    // M1U0I1E0 的原始屏幕资料中，横条持续19个BVH帧；它是该动作里的稳定
    // “闭眼搜索”姿态，而不是可被打散的通用眨眼过渡帧。
    search_eyes_closed: atomicFrame(1, eyePair('bar', { rotationDeg: 2, left: { rotationDeg: -2 } })),
    dizzy_cross: atomicFrame(180, eyePair('cross', { scale: 0.9 })),
    dizzy_cross_tilt: atomicFrame(180, eyePair('cross', { rotationDeg: 12, scale: 0.9 })),
});

// 同一 transition 的帧必须完整且连续地按此处顺序使用；下面的校验会拒绝打散、倒序或漏帧。
export const FACE_TRANSITION_SEQUENCES = Object.freeze({
    blink: Object.freeze(['blink_narrow_in', 'blink_closed', 'blink_narrow_out']),
    happy_blink: Object.freeze(['happy_lid_in', 'happy_blink_closed', 'happy_lid_out']),
    wary_blink: Object.freeze(['wary_narrow_in', 'wary_blink_closed', 'wary_narrow_out']),
    sleep_peek: Object.freeze(['sleepy_lift_in', 'sleepy_peek', 'sleepy_lift_out']),
    shy_flash: Object.freeze(['shy_flash_in', 'blank', 'shy_flash_out']),
});

// BVH 本地帧 -> 屏幕原子帧。只有 sourceFrameCount 和 phase 同时匹配时才启用，
// 防止未来替换动作资产后继续套用过期的表情时序。
export const BVH_FRAME_FACE_TIMELINES = Object.freeze({
    M1U0I1E0: Object.freeze({
        phase: 'single',
        sourceFrameCount: 142,
        segments: Object.freeze([
            Object.freeze({ startFrame: 0, endFrame: 32, frame: 'curious_open' }),
            Object.freeze({ startFrame: 33, endFrame: 51, frame: 'search_eyes_closed' }),
            Object.freeze({ startFrame: 52, endFrame: 141, frame: 'curious_open' }),
        ]),
    }),
});

const arrange = (...segments) => Object.freeze(segments.flat());
const transition = (name) => FACE_TRANSITION_SEQUENCES[name];
const IDLE = arrange(['idle_open', 'idle_open'], transition('blink'));
const CURIOUS = arrange(['curious_open', 'curious_open'], transition('blink'), ['curious_open']);
const HAPPY = arrange(['happy_arc', 'happy_arc'], transition('happy_blink'), ['happy_arc']);
const WARY = arrange(['wary_lid', 'wary_lid'], transition('wary_blink'), ['wary_lid']);
const SLEEPY = arrange(['sleepy_bar', 'sleepy_bar'], transition('sleep_peek'), ['sleepy_bar']);
const SHY = arrange(['shy_chevron', 'shy_chevron'], transition('shy_flash'), ['shy_chevron']);
const SAD = arrange(['sad_arc', 'sad_arc'], transition('blink'), ['sad_arc']);
const DIZZY = Object.freeze(['dizzy_cross', 'dizzy_cross_tilt']);

// 动作码 -> 原子帧序列。这里是为“每个动作”安排表情的唯一入口；
// 例如把 M2U0I1E1 改成 arrange(['happy_arc'], transition('happy_blink'), ['happy_arc'])。
export const ACTION_FACE_TIMELINES = Object.freeze({
    M1U0I0E0: CURIOUS, M1U0I0E1: CURIOUS, M1U0I1E0: CURIOUS, M1U0I1E1: CURIOUS,
    M1U1I0E0: WARY,    M1U1I0E1: WARY,    M1U1I1E0: SHY,     M1U1I1E1: SHY,

    M2U0I0E0: HAPPY,   M2U0I0E1: HAPPY,   M2U0I1E0: HAPPY,   M2U0I1E1: HAPPY,
    M2U1I0E0: WARY,    M2U1I0E1: WARY,    M2U1I1E0: SHY,     M2U1I1E1: SHY,

    M3U0I0E0: HAPPY,   M3U0I0E1: HAPPY,   M3U0I1E0: HAPPY,   M3U0I1E1: HAPPY,
    M3U1I0E0: SAD,     M3U1I0E1: SAD,     M3U1I1E0: SHY,     M3U1I1E1: SHY,

    M4U0I0E0: SLEEPY,  M4U0I0E1: IDLE,    M4U0I1E0: SLEEPY,  M4U0I1E1: IDLE,
    M4U1I0E0: SAD,     M4U1I0E1: SAD,     M4U1I1E0: SLEEPY,  M4U1I1E1: SHY,

    SAFETY_OVERRIDE: DIZZY,
    COMMAND_STOP: WARY,
});

export function timelineForAction(actionCode) {
    const timeline = ACTION_FACE_TIMELINES[actionCode] || IDLE;
    assertTransitionOrder(timeline, actionCode || 'default');
    return timeline;
}

/** Return a frame synchronized to the active BVH segment, or null when none is configured. */
export function frameFaceAt(actionCode, playbackContext) {
    const schedule = BVH_FRAME_FACE_TIMELINES[actionCode];
    if (!schedule || playbackContext?.phase !== schedule.phase || playbackContext?.frame == null) return null;
    if (playbackContext.frame_count !== schedule.sourceFrameCount) return null;
    const bvhFrame = Math.floor(playbackContext.frame);
    const segment = schedule.segments.find(({ startFrame, endFrame }) => bvhFrame >= startFrame && bvhFrame <= endFrame);
    if (!segment) return null;
    return {
        key: segment.frame,
        frame: FACE_ATOMIC_FRAMES[segment.frame],
        bvhFrame,
        source: 'bvh-frame',
        transitionStep: null,
        transitionLength: null,
    };
}

const entryKey = (entry) => (typeof entry === 'string' ? entry : entry.frame);

/** Reject an action timeline when it splits, skips or reverses a transition sequence. */
export function assertTransitionOrder(timeline, label = 'timeline') {
    for (let index = 0; index < timeline.length;) {
        const key = entryKey(timeline[index]);
        const frame = FACE_ATOMIC_FRAMES[key];
        if (!frame) throw new Error(`${label}: 找不到原子帧 ${key}`);
        if (frame.role !== 'transition') {
            index += 1;
            continue;
        }
        const expected = FACE_TRANSITION_SEQUENCES[frame.transition];
        if (!expected || key !== expected[0]) {
            throw new Error(`${label}: 过渡帧 ${key} 必须从 ${frame.transition} 的第 1 帧开始`);
        }
        for (let offset = 0; offset < expected.length; offset += 1) {
            if (entryKey(timeline[index + offset]) !== expected[offset]) {
                throw new Error(`${label}: 过渡序列 ${frame.transition} 必须连续为 ${expected.join(' → ')}`);
            }
        }
        index += expected.length;
    }
}

export function atomicFrameAt(timeline, elapsedMs) {
    const entries = timeline.length ? timeline : IDLE;
    const durationOf = (entry) => {
        const spec = typeof entry === 'string' ? { frame: entry } : entry;
        return Math.max(1, Number(spec.durationMs ?? FACE_ATOMIC_FRAMES[spec.frame]?.durationMs) || 1);
    };
    const totalDuration = entries.reduce((total, entry) => total + durationOf(entry), 0);
    let cursor = ((elapsedMs % totalDuration) + totalDuration) % totalDuration;
    for (const entry of entries) {
        const spec = typeof entry === 'string' ? { frame: entry } : entry;
        const duration = durationOf(entry);
        if (cursor < duration) {
            const frame = FACE_ATOMIC_FRAMES[spec.frame] || FACE_ATOMIC_FRAMES.idle_open;
            const sequence = frame.transition ? FACE_TRANSITION_SEQUENCES[frame.transition] : null;
            return {
                key: spec.frame,
                frame,
                transitionStep: sequence ? sequence.indexOf(spec.frame) + 1 : null,
                transitionLength: sequence?.length ?? null,
            };
        }
        cursor -= duration;
    }
    return { key: 'idle_open', frame: FACE_ATOMIC_FRAMES.idle_open };
}
