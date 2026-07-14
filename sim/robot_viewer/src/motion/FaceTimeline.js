// 邦布程序化表情库。
//
// 编辑方式：
// 1. 在 FACE_PRIMITIVES 定义新的基础图元；
// 2. 用 eyePair() 在 FACE_ATOMIC_FRAMES 组合左右眼（可单独调整位置、旋转、缩放）；
// 3. 在 ACTION_FACE_TIMELINES 为动作码按顺序排入原子帧。
//
// 原子帧的 durationMs 决定默认停留时间；动作时间线可写
// { frame: 'frame_name', durationMs: 80 } 覆盖该时长。

export const FACE_CANVAS = Object.freeze({ width: 1100, height: 450, color: '#b7fc3c' });

export const FACE_PRIMITIVES = Object.freeze({
    ring: Object.freeze({ kind: 'ring', radius: 72, lineWidth: 42 }),
    smileArc: Object.freeze({ kind: 'arc', radius: 82, lineWidth: 42, startDeg: 20, endDeg: 160 }),
    frownArc: Object.freeze({ kind: 'arc', radius: 82, lineWidth: 42, startDeg: 200, endDeg: 340 }),
    bar: Object.freeze({ kind: 'bar', width: 140, height: 38 }),
    chevron: Object.freeze({ kind: 'chevron', width: 105, height: 105, lineWidth: 40 }),
    cross: Object.freeze({ kind: 'cross', width: 122, height: 38 }),
});

const freezeEye = (eye) => Object.freeze({ x: 0, y: 0, rotationDeg: 0, scale: 1, mirror: false, ...eye });

/**
 * A mirrored eye pair. `left` and `right` can override x/y/rotationDeg/scale.
 * The left eye mirrors the primitive by default, which turns one chevron into < >.
 */
export function eyePair(primitive, options = {}) {
    const { x = 230, y = 0, rotationDeg = 0, scale = 1, left = {}, right = {} } = options;
    return Object.freeze([
        freezeEye({ primitive, x: -x, y, rotationDeg, scale, mirror: true, ...left }),
        freezeEye({ primitive, x, y, rotationDeg, scale, ...right }),
    ]);
}

const atomicFrame = (durationMs, eyes) => Object.freeze({ durationMs, eyes: Object.freeze(eyes) });

// 原子帧：每一项都是可被任意动作时间线复用、重排或单独改造的最小表情单位。
export const FACE_ATOMIC_FRAMES = Object.freeze({
    idle_open: atomicFrame(1200, eyePair('ring')),
    blink_chevron: atomicFrame(90, eyePair('chevron', { scale: 0.72 })),
    blink_closed: atomicFrame(110, eyePair('bar', { scale: 0.82 })),
    curious_open: atomicFrame(650, eyePair('ring', { left: { y: -16, rotationDeg: -8 }, right: { y: 16, rotationDeg: 8 } })),
    happy_arc: atomicFrame(700, eyePair('smileArc', { y: -12 })),
    happy_blink: atomicFrame(100, eyePair('smileArc', { y: 4, scale: 0.72 })),
    wary_lid: atomicFrame(700, eyePair('frownArc', { y: 8 })),
    wary_chevron: atomicFrame(150, eyePair('chevron', { scale: 0.82, rotationDeg: 8 })),
    sleepy_bar: atomicFrame(1000, eyePair('bar', { rotationDeg: 2, left: { rotationDeg: -2 } })),
    sleepy_peek: atomicFrame(260, eyePair('smileArc', { y: 20, scale: 0.62 })),
    shy_chevron: atomicFrame(600, eyePair('chevron', { y: 12, scale: 0.82, left: { y: 30 }, right: { y: -6 } })),
    sad_arc: atomicFrame(750, eyePair('frownArc', { y: 8, scale: 0.9 })),
    dizzy_cross: atomicFrame(180, eyePair('cross', { scale: 0.9 })),
    dizzy_cross_tilt: atomicFrame(180, eyePair('cross', { rotationDeg: 12, scale: 0.9 })),
    blank: atomicFrame(80, []),
});

const IDLE = Object.freeze(['idle_open', 'idle_open', 'blink_chevron', 'blink_closed', 'blink_chevron']);
const CURIOUS = Object.freeze(['curious_open', 'curious_open', 'blink_chevron', 'curious_open']);
const HAPPY = Object.freeze(['happy_arc', 'happy_arc', 'happy_blink', 'happy_arc']);
const WARY = Object.freeze(['wary_lid', 'wary_lid', 'wary_chevron', 'wary_lid']);
const SLEEPY = Object.freeze(['sleepy_bar', 'sleepy_bar', 'sleepy_peek', 'sleepy_bar']);
const SHY = Object.freeze(['shy_chevron', 'shy_chevron', 'blank', 'shy_chevron']);
const SAD = Object.freeze(['sad_arc', 'sad_arc', 'blink_closed', 'sad_arc']);
const DIZZY = Object.freeze(['dizzy_cross', 'dizzy_cross_tilt']);

// 动作码 -> 原子帧序列。这里是为“每个动作”安排表情的唯一入口；
// 例如把 M2U0I1E1 改成 ['happy_arc', 'blink_closed', 'happy_arc'] 即可。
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
    return ACTION_FACE_TIMELINES[actionCode] || IDLE;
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
        if (cursor < duration) return { key: spec.frame, frame: FACE_ATOMIC_FRAMES[spec.frame] || FACE_ATOMIC_FRAMES.idle_open };
        cursor -= duration;
    }
    return { key: 'idle_open', frame: FACE_ATOMIC_FRAMES.idle_open };
}
