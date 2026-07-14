// 邦布表情原子帧库。
//
// 数据从 assets/emotion_frames 的 640 × 262 原始 PNG 库逐类复核而来。
// 每个 category 都保留原始 frame_00 → frame_15 的严格顺序（4 FPS）；PNG 只作
// 校准资料，运行时绘制的是下面的基础图元与每帧独立的左右变换参数。

export const FACE_CANVAS = Object.freeze({ width: 640, height: 262, color: '#b7fc3c' });

export const FACE_PRIMITIVES = Object.freeze({
    ellipseRing: Object.freeze({ kind: 'ellipseRing', radiusX: 67, radiusY: 67, lineWidth: 30 }),
    ellipseArc: Object.freeze({ kind: 'ellipseArc', radiusX: 67, radiusY: 67, lineWidth: 30, startDeg: 20, endDeg: 160 }),
    bar: Object.freeze({ kind: 'bar', width: 164, height: 30 }),
    chevron: Object.freeze({ kind: 'chevron', width: 96, height: 92, lineWidth: 29 }),
    cross: Object.freeze({ kind: 'cross', width: 122, height: 38 }),
});

const FRAME_DURATION_MS = 250; // manifest.json 的 fps: 4.0
const freezeEye = (eye) => Object.freeze({ x: 0, y: 0, rotationDeg: 0, scale: 1, mirror: false, geometry: {}, ...eye });
const atomicFrame = (eyes, metadata = {}) => Object.freeze({
    durationMs: FRAME_DURATION_MS,
    eyes: Object.freeze(eyes.map(freezeEye)),
    role: 'key',
    sourceCategory: null,
    sourceFrame: null,
    ...metadata,
});

const eye = (primitive, options = {}) => ({ primitive, ...options });
const pair = (primitive, options = {}) => {
    const { x = 128, y = 0, geometry = {}, left = {}, right = {} } = options;
    const build = (sign, side) => eye(primitive, {
        x: side.x ?? sign * x,
        y: side.y ?? y,
        geometry: { ...geometry, ...side.geometry },
        ...side,
    });
    return [build(-1, left), build(1, right)];
};

// 左右眼默认是独立实例，不自动镜像。仅尖括号的右眼在原始帧中需要镜像。
const rings = (options = {}) => pair('ellipseRing', options);
const lowerArcs = ({ geometry = {}, ...options } = {}) => pair('ellipseArc', {
    x: 135,
    geometry: { startDeg: 20, endDeg: 160, ...geometry },
    ...options,
});
const upperArcs = ({ geometry = {}, ...options } = {}) => pair('ellipseArc', {
    x: 136,
    y: 64,
    geometry: { startDeg: 200, endDeg: 340, ...geometry },
    ...options,
});
const bars = (options = {}) => {
    const { angle = 2.8, ...rest } = options;
    return pair('bar', {
        x: 136,
        ...rest,
        left: { rotationDeg: -angle, ...(rest.left || {}) },
        right: { rotationDeg: angle, ...(rest.right || {}) },
    });
};
const chevrons = (options = {}) => pair('chevron', {
    ...options,
    // 原始 excited 帧为左 >、右 <，而不是左 <、右 >。
    left: { mirror: false, ...(options.left || {}) },
    right: { mirror: true, ...(options.right || {}) },
});
const crosses = (options = {}) => pair('cross', { x: 125, ...options });
const blank = () => [];

const sourceFrames = {};
const registerSourceSequence = (category, specs) => Object.freeze(specs.map((spec, index) => {
    const key = `${category}_${String(index).padStart(2, '0')}`;
    sourceFrames[key] = atomicFrame(spec.eyes, {
        role: spec.role || 'key',
        sourceCategory: category,
        sourceFrame: index,
    });
    return key;
}));
const key = (eyes) => ({ eyes });
const transition = (eyes) => ({ eyes, role: 'transition' });

// 以下 7 组每项均对应同名 PNG 的帧号。只在原始素材持续改变的区段标 transition，
// 不再把不同类别的帧拼成臆测的“通用眨眼/小弧形”过渡。
const normal = registerSourceSequence('normal', [
    key(rings()), key(rings()), key(rings()), key(rings()), key(rings()),
    transition(rings({ geometry: { radiusY: 77 } })),
    transition(rings({ geometry: { radiusX: 74, radiusY: 66 } })),
    transition(rings({ x: 128.5, geometry: { radiusX: 63, radiusY: 67 } })),
    key(rings()), key(rings()),
    transition(rings({ x: 128.5, geometry: { radiusX: 68, radiusY: 69 }, left: { x: -129 } })),
    transition(rings({ geometry: { radiusY: 64 } })),
    transition(rings({ geometry: { radiusY: 66 } })),
    key(rings()), key(rings()), key(rings()),
]);

const serious = registerSourceSequence('serious', [
    key(rings()), key(rings()), key(rings()), transition(rings({ geometry: { radiusY: 70 } })),
    key(lowerArcs()), key(lowerArcs({ y: 3 })), key(lowerArcs({ y: 3 })), key(lowerArcs({ y: 3 })),
    key(lowerArcs({ y: 3 })), key(lowerArcs({ y: 3 })), key(lowerArcs({ y: 3 })),
    transition(rings({ geometry: { radiusY: 76 } })), key(rings()), key(rings()), key(rings()), key(rings()),
]);

const happyMixed = [
    eye('ellipseArc', { x: -136, y: 64, geometry: { startDeg: 200, endDeg: 340 } }),
    eye('chevron', { x: 146, y: -19, mirror: true }),
];
const happy = registerSourceSequence('happy', [
    key(rings()), key(rings()), key(rings()),
    transition(upperArcs()), key(upperArcs()), key(upperArcs({ y: 62, geometry: { radiusY: 69 } })),
    key(upperArcs({ y: 55, geometry: { radiusY: 76 } })), key(upperArcs({ y: 58, geometry: { radiusY: 72 } })),
    key(upperArcs({ y: 58, geometry: { radiusY: 72 } })), key(upperArcs({ y: 55, geometry: { radiusY: 76 } })),
    key(upperArcs()), key(upperArcs({ y: 55, geometry: { radiusY: 75 } })), key(upperArcs()),
    transition(happyMixed), transition(happyMixed), transition(rings({ geometry: { radiusY: 79 } })),
]);

const sad = registerSourceSequence('sad', [
    key(rings()), key(rings()), key(rings()), transition(rings({ geometry: { radiusY: 70 } })),
    key(lowerArcs({ x: 128 })), key(lowerArcs({ x: 128 })),
    key(lowerArcs({ x: 130, y: -4, geometry: { radiusY: 58 } })),
    key(lowerArcs({ x: 132, y: -7, geometry: { radiusY: 52 } })),
    key(lowerArcs({ x: 128 })), key(lowerArcs({ x: 132, y: -8, geometry: { radiusY: 48 } })),
    key(lowerArcs({ x: 130, y: -2, geometry: { radiusY: 61 } })),
    key(lowerArcs({ x: 133, y: -9, geometry: { radiusY: 45 } })),
    transition(rings({ geometry: { radiusY: 76 } })), key(rings()), key(rings()), key(rings()),
]);

const sleepy = registerSourceSequence('sleepy', [
    key(rings()), transition(rings({ geometry: { radiusY: 50 } })), key(rings()),
    transition(rings({ geometry: { radiusY: 58 } })), transition(rings({ geometry: { radiusY: 38 } })),
    transition(rings({ geometry: { radiusY: 42 } })), transition(rings({ geometry: { radiusY: 22 } })),
    key(bars()), key(bars({ geometry: { height: 43 }, y: -2 })), key(bars({ geometry: { height: 29 }, y: -1 })),
    key(bars({ geometry: { height: 23 }, y: -1 })), key(bars({ geometry: { height: 43 }, y: -2 })),
    key(bars({ geometry: { height: 28 }, y: -1 })), key(bars({ geometry: { height: 20 } })),
    key(bars({ geometry: { height: 27 } })), transition(rings({ geometry: { radiusY: 73 } })),
]);

const excited = registerSourceSequence('excited', [
    key(rings()), key(rings()), key(rings()),
    transition(chevrons({ left: { x: -147, y: 16 }, right: { x: 146, y: -19 } })),
    key(chevrons({ left: { x: -147, y: 16 }, right: { x: 146, y: -19 } })),
    key(chevrons({ left: { x: -144, y: 15, geometry: { height: 80 } }, right: { x: 143, y: -18, geometry: { height: 80 } } })),
    key(chevrons({ left: { x: -141, y: 14, geometry: { height: 68 } }, right: { x: 140, y: -17, geometry: { height: 68 } } })),
    key(chevrons({ left: { x: -152, y: 17, geometry: { height: 108 } }, right: { x: 151, y: -20, geometry: { height: 108 } } })),
    key(chevrons({ left: { x: -143, y: 15, geometry: { height: 78 } }, right: { x: 140, y: 16, geometry: { height: 78 } } })),
    key(chevrons({ left: { x: -146, y: 16, geometry: { height: 88 } }, right: { x: 145, y: -19, geometry: { height: 88 } } })),
    key(chevrons({ left: { x: -151, y: 17, geometry: { height: 106 } }, right: { x: 148, y: 17, geometry: { height: 106 } } })),
    key(chevrons({ left: { x: -147, y: 16 }, right: { x: 146, y: -19 } })), transition(blank()),
    transition(rings()), key(upperArcs()), key(rings()),
]);

const dizzy = registerSourceSequence('dizzy', [
    key(rings()), key(rings()), key(rings()), transition(rings({ geometry: { radiusY: 73 } })),
    key(crosses()), key(crosses()), key(crosses()), key(crosses()), key(crosses()), key(crosses()), key(crosses()),
    transition(rings({ geometry: { radiusY: 79 } })), key(rings()), key(rings()), key(rings()), key(rings()),
]);

// 用户提供的 M1U0I1E0 专属资料：睁眼段循环 dizzy 的连续圆环变化帧，
// 33–51 循环 sleepy 的连续闭眼条形帧；不引用孤立表情帧。
const m1SearchOpen = atomicFrame(rings(), { sourceCategory: 'M1U0I1E0', sourceFrame: 'open' });
const m1SearchClosed = atomicFrame(bars(), { sourceCategory: 'M1U0I1E0', sourceFrame: 'closed' });

export const FACE_ATOMIC_FRAMES = Object.freeze({
    ...sourceFrames,
    m1_search_open: m1SearchOpen,
    m1_search_closed: m1SearchClosed,
});

export const SOURCE_FACE_TIMELINES = Object.freeze({ normal, serious, happy, sad, sleepy, excited, dizzy });
// 睡觉是稳定闭眼态，只循环原帧 07–14；半梦半醒需要完整经历睁眼、收窄、闭眼与回睁，
// 因此保留 00–15 的全序列。
export const SLEEPY_SLEEP_LOOP = Object.freeze(sleepy.slice(7, 15));
export const SLEEPY_HALF_AWAKE_TIMELINE = sleepy;
export const FACE_TRANSITION_SEQUENCES = Object.freeze({
    normal: Object.freeze(normal.slice(5, 8)),
    serious: Object.freeze([serious[3], serious[11]]),
    happy: Object.freeze([happy[3], happy[13], happy[14], happy[15]]),
    sad: Object.freeze([sad[3], sad[12]]),
    sleepy: Object.freeze(sleepy.slice(1, 7).concat(sleepy[15])),
    excited: Object.freeze([excited[3], excited[12], excited[13]]),
    dizzy: Object.freeze([dizzy[3], dizzy[11]]),
});

// 恢复 PNG 查看器中已经存在的动作码 → 类别语义；不再凭动作名称重猜情绪。
export function emotionForAction(code) {
    if (code === 'SAFETY_OVERRIDE') return 'dizzy';
    if (code === 'COMMAND_STOP') return 'serious';
    if (code === 'M4U0I0E0' || code === 'M4U1I1E0') return 'sleepy';
    if (String(code).startsWith('M4')) return 'normal';
    if (String(code).startsWith('M3')) return code.includes('U0I1E1') ? 'excited' : (code.includes('U0') ? 'happy' : 'sad');
    if (String(code).startsWith('M2')) return code.includes('U0I1E1') ? 'excited' : (code.includes('U0') ? 'happy' : 'serious');
    if (String(code).startsWith('M1')) return code.includes('U1') ? 'serious' : 'normal';
    return 'normal';
}

const actionCodes = ['M1', 'M2', 'M3', 'M4'].flatMap((motion) => ['U0', 'U1'].flatMap((user) =>
    ['I0', 'I1'].flatMap((intent) => ['E0', 'E1'].map((emotion) => `${motion}${user}${intent}${emotion}`))));
export const ACTION_FACE_TIMELINES = Object.freeze({
    ...Object.fromEntries(actionCodes.map((code) => [code, SOURCE_FACE_TIMELINES[emotionForAction(code)]])),
    M4U0I0E0: SLEEPY_SLEEP_LOOP,
    M4U0I1E0: SLEEPY_HALF_AWAKE_TIMELINE,
    SAFETY_OVERRIDE: dizzy,
    COMMAND_STOP: serious,
});

export const BVH_FRAME_FACE_TIMELINES = Object.freeze({
    M1U0I1E0: Object.freeze({
        phase: 'single',
        sourceFrameCount: 142,
        segments: Object.freeze([
            Object.freeze({ startFrame: 0, endFrame: 32, frames: Object.freeze(['dizzy_00', 'dizzy_01', 'dizzy_02', 'dizzy_03']) }),
            Object.freeze({ startFrame: 33, endFrame: 51, frames: Object.freeze(['sleepy_07', 'sleepy_08', 'sleepy_09', 'sleepy_10', 'sleepy_11', 'sleepy_12', 'sleepy_13', 'sleepy_14']) }),
            Object.freeze({ startFrame: 52, endFrame: 141, frames: Object.freeze(['dizzy_00', 'dizzy_01', 'dizzy_02', 'dizzy_03']) }),
        ]),
    }),
});

export function timelineForAction(actionCode) {
    return ACTION_FACE_TIMELINES[actionCode] || normal;
}

export function frameFaceAt(actionCode, playbackContext) {
    const schedule = BVH_FRAME_FACE_TIMELINES[actionCode];
    if (!schedule || playbackContext?.phase !== schedule.phase || playbackContext?.frame == null) return null;
    if (playbackContext.frame_count !== schedule.sourceFrameCount) return null;
    const bvhFrame = Math.floor(playbackContext.frame);
    const segment = schedule.segments.find(({ startFrame, endFrame }) => bvhFrame >= startFrame && bvhFrame <= endFrame);
    if (!segment) return null;
    const frameKeys = segment.frames || [segment.frame];
    const key = frameKeys[(bvhFrame - segment.startFrame) % frameKeys.length];
    return {
        key,
        frame: FACE_ATOMIC_FRAMES[key],
        bvhFrame,
        source: 'bvh-frame',
        transitionStep: null,
        transitionLength: null,
    };
}

/** Verify that a timeline only refers to audited source atoms. */
export function assertTransitionOrder(timeline, label = 'timeline') {
    for (const entry of timeline) {
        const frame = FACE_ATOMIC_FRAMES[typeof entry === 'string' ? entry : entry.frame];
        if (!frame) throw new Error(`${label}: 找不到原始表情原子帧`);
    }
}

export function atomicFrameAt(timeline, elapsedMs) {
    const entries = timeline?.length ? timeline : normal;
    const totalDuration = entries.reduce((total, entry) => total + Math.max(1, FACE_ATOMIC_FRAMES[entry]?.durationMs || FRAME_DURATION_MS), 0);
    let cursor = ((elapsedMs % totalDuration) + totalDuration) % totalDuration;
    for (const keyName of entries) {
        const frame = FACE_ATOMIC_FRAMES[keyName];
        const duration = Math.max(1, frame?.durationMs || FRAME_DURATION_MS);
        if (cursor < duration) return { key: keyName, frame, transitionStep: null, transitionLength: null };
        cursor -= duration;
    }
    return { key: normal[0], frame: FACE_ATOMIC_FRAMES[normal[0]], transitionStep: null, transitionLength: null };
}
