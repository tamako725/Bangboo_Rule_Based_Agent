import * as THREE from 'three';
import { FACE_ATOMIC_FRAMES, FACE_CANVAS, FACE_PRIMITIVES, atomicFrameAt, frameFaceAt, timelineForAction } from './FaceTimeline.js';

const FACE_SCREEN_WIDTH = 0.148;
// 物理屏幕和 Canvas 必须使用同一宽高比，避免图元在三维屏上再次拉伸。
const FACE_SCREEN_HEIGHT = FACE_SCREEN_WIDTH * FACE_CANVAS.height / FACE_CANVAS.width;
const FACE_SCREEN_CENTER = [0.085, 0.0, 0.050 - FACE_SCREEN_WIDTH / 2 + 0.060];
const FACE_SCREEN_Y_ROTATION = THREE.MathUtils.degToRad(-25);

/** A procedural, atomic-frame display rigidly parented to the URDF yaw_link. */
export class FaceDisplay {
    constructor(model) {
        this.model = model;
        this.activeAction = null;
        this.actionStartedAt = performance.now();
        this.lastFrameKey = null;
        this.currentFrame = null;
        this.canvas = document.createElement('canvas');
        this.canvas.width = FACE_CANVAS.width;
        this.canvas.height = FACE_CANVAS.height;
        this.context = this.canvas.getContext('2d');
        this.texture = new THREE.CanvasTexture(this.canvas);
        this.texture.colorSpace = THREE.SRGBColorSpace;
        this.texture.minFilter = THREE.LinearFilter;
        this.texture.magFilter = THREE.LinearFilter;
        this.material = null;
        this.mount = null;
    }

    async attach() {
        const yawLink = this.model.getLink?.('yaw_link')?.threeObject || this.model.links?.yaw_link;
        if (!yawLink) throw new Error('未找到 yaw_link，无法挂载面部屏幕');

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
        this.drawFrame(FACE_ATOMIC_FRAMES.idle_open);
    }

    update(actionCode, playbackContext) {
        if (!this.material) return null;
        if (actionCode !== this.activeAction) {
            this.activeAction = actionCode;
            this.actionStartedAt = performance.now();
            this.lastFrameKey = null;
        }
        const frame = frameFaceAt(actionCode, playbackContext)
            || atomicFrameAt(timelineForAction(actionCode), performance.now() - this.actionStartedAt);
        if (frame.key !== this.lastFrameKey) {
            this.lastFrameKey = frame.key;
            this.drawFrame(frame.frame);
        }
        this.currentFrame = frame;
        return frame;
    }

    drawFrame(frame) {
        const context = this.context;
        context.fillStyle = '#000000';
        context.fillRect(0, 0, this.canvas.width, this.canvas.height);
        for (const eye of frame.eyes) this.drawEye(eye);
        this.texture.needsUpdate = true;
        this.material.map = this.texture;
        this.material.emissiveMap = this.texture;
        this.material.needsUpdate = true;
    }

    drawEye(eye) {
        const basePrimitive = FACE_PRIMITIVES[eye.primitive];
        const primitive = basePrimitive && { ...basePrimitive, ...eye.geometry };
        if (!primitive) return;
        const context = this.context;
        context.save();
        context.translate(this.canvas.width / 2 + eye.x, this.canvas.height / 2 + eye.y);
        if (eye.mirror) context.scale(-1, 1);
        context.rotate(THREE.MathUtils.degToRad(eye.rotationDeg));
        context.scale(eye.scale, eye.scale);
        context.strokeStyle = FACE_CANVAS.color;
        context.fillStyle = FACE_CANVAS.color;
        context.lineWidth = primitive.lineWidth || 1;
        context.lineCap = 'butt';
        context.lineJoin = 'miter';
        context.shadowColor = FACE_CANVAS.color;
        context.shadowBlur = 9;
        this.drawPrimitive(primitive);
        context.restore();
    }

    drawPrimitive(primitive) {
        const context = this.context;
        if (primitive.kind === 'ellipseRing') {
            context.beginPath();
            context.ellipse(0, 0, primitive.radiusX, primitive.radiusY, 0, 0, Math.PI * 2);
            context.stroke();
        } else if (primitive.kind === 'ellipseArc') {
            context.beginPath();
            context.ellipse(0, 0, primitive.radiusX, primitive.radiusY, 0,
                THREE.MathUtils.degToRad(primitive.startDeg), THREE.MathUtils.degToRad(primitive.endDeg));
            context.stroke();
        } else if (primitive.kind === 'bar') {
            context.fillRect(-primitive.width / 2, -primitive.height / 2, primitive.width, primitive.height);
        } else if (primitive.kind === 'chevron') {
            context.beginPath();
            context.moveTo(-primitive.width / 2, -primitive.height / 2);
            context.lineTo(primitive.width / 2, 0);
            context.lineTo(-primitive.width / 2, primitive.height / 2);
            context.stroke();
        } else if (primitive.kind === 'cross') {
            context.rotate(Math.PI / 4);
            context.fillRect(-primitive.width / 2, -primitive.height / 2, primitive.width, primitive.height);
            context.rotate(Math.PI / 2);
            context.fillRect(-primitive.width / 2, -primitive.height / 2, primitive.width, primitive.height);
        }
    }
}
