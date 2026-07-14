import * as THREE from 'three';

const FACE_SCREEN_WIDTH = 0.148;
const FACE_SCREEN_HEIGHT = FACE_SCREEN_WIDTH * 900 / 2200;
const FACE_SCREEN_CENTER = [0.085, 0.0, 0.050 - FACE_SCREEN_WIDTH / 2 + 0.060];
const FACE_SCREEN_Y_ROTATION = THREE.MathUtils.degToRad(-25);

function emotionForAction(code) {
    if (code === 'SAFETY_OVERRIDE') return 'dizzy';
    if (code === 'COMMAND_STOP') return 'serious';
    if (code === 'M4U0I0E0' || code === 'M4U1I1E0') return 'sleepy';
    if (String(code).startsWith('M4')) return 'normal';
    if (String(code).startsWith('M3')) return code.includes('U0I1E1') ? 'excited' : (code.includes('U0') ? 'happy' : 'sad');
    if (String(code).startsWith('M2')) return code.includes('U0I1E1') ? 'excited' : (code.includes('U0') ? 'happy' : 'serious');
    if (String(code).startsWith('M1')) return code.includes('U1') ? 'serious' : 'normal';
    return 'normal';
}

/** A texture-backed display rigidly parented to the URDF yaw_link. */
export class FaceDisplay {
    constructor(model) {
        this.model = model;
        this.frames = {};
        this.fps = 4;
        this.activeEmotion = null;
        this.emotionStartedAt = performance.now();
        this.lastFrame = null;
        this.textureCache = new Map();
        this.textureLoader = new THREE.TextureLoader();
        this.material = null;
        this.mount = null;
    }

    async attach() {
        const yawLink = this.model.getLink?.('yaw_link')?.threeObject || this.model.links?.yaw_link;
        if (!yawLink) throw new Error('未找到 yaw_link，无法挂载面部屏幕');

        const manifestResponse = await fetch('/bangboo-emotions/manifest.json');
        if (!manifestResponse.ok) throw new Error('未找到表情帧清单');
        const manifest = await manifestResponse.json();
        this.frames = manifest.animations || {};
        this.fps = Math.max(Number(manifest.fps) || 4, 0.1);

        this.mount = new THREE.Group();
        this.mount.name = 'BangbooFaceDisplay';
        this.mount.position.set(...FACE_SCREEN_CENTER);
        this.mount.rotation.y = FACE_SCREEN_Y_ROTATION;
        yawLink.add(this.mount);

        const bezel = new THREE.Mesh(
            new THREE.BoxGeometry(0.006, FACE_SCREEN_WIDTH + 0.012, FACE_SCREEN_HEIGHT + 0.012),
            new THREE.MeshStandardMaterial({ color: 0x030303, roughness: 0.35 }),
        );
        this.mount.add(bezel);

        const geometry = new THREE.BufferGeometry();
        const halfWidth = FACE_SCREEN_WIDTH / 2;
        const halfHeight = FACE_SCREEN_HEIGHT / 2;
        geometry.setAttribute('position', new THREE.Float32BufferAttribute([
            0.0035, -halfWidth, -halfHeight,
            0.0035, halfWidth, -halfHeight,
            0.0035, halfWidth, halfHeight,
            0.0035, -halfWidth, halfHeight,
        ], 3));
        geometry.setAttribute('uv', new THREE.Float32BufferAttribute([
            0, 0, 1, 0, 1, 1, 0, 1,
        ], 2));
        geometry.setIndex([0, 1, 2, 0, 2, 3]);
        geometry.computeVertexNormals();
        this.material = new THREE.MeshStandardMaterial({
            color: 0xffffff,
            emissive: 0xffffff,
            emissiveIntensity: 1.0,
            roughness: 0.45,
            side: THREE.DoubleSide,
            toneMapped: false,
        });
        this.mount.add(new THREE.Mesh(geometry, this.material));
    }

    update(actionCode) {
        if (!this.material || !this.frames.normal) return;
        const emotion = this.frames[emotionForAction(actionCode)] ? emotionForAction(actionCode) : 'normal';
        if (emotion !== this.activeEmotion) {
            this.activeEmotion = emotion;
            this.emotionStartedAt = performance.now();
            this.lastFrame = null;
        }
        const frames = this.frames[emotion];
        const index = Math.floor((performance.now() - this.emotionStartedAt) / 1000 * this.fps) % frames.length;
        const framePath = frames[index];
        if (framePath !== this.lastFrame) {
            this.lastFrame = framePath;
            this.setFrame(framePath);
        }
    }

    setFrame(framePath) {
        let texture = this.textureCache.get(framePath);
        if (!texture) {
            texture = this.textureLoader.load(`/bangboo-emotions/${framePath}`);
            texture.colorSpace = THREE.SRGBColorSpace;
            this.textureCache.set(framePath, texture);
        }
        this.material.map = texture;
        this.material.emissiveMap = texture;
        this.material.needsUpdate = true;
    }
}
