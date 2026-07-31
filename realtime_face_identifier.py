"""InsightFace buffalo_l asynchronous identity inference for the live loop."""
import os
from concurrent.futures import ThreadPoolExecutor
import cv2
import numpy as np
import user_library

class InsightFaceIdentifier:
    """Run slow SCRFD/ArcFace inference away from the camera/rendering thread."""
    def __init__(self, library, app=None):
        self.library = library
        if app is None:
            import onnxruntime as ort
            from insightface.app import FaceAnalysis
            available = ort.get_available_providers()
            providers = (["CUDAExecutionProvider", "CPUExecutionProvider"]
                         if "CUDAExecutionProvider" in available else ["CPUExecutionProvider"])
            app = FaceAnalysis(name="buffalo_l", root=os.path.expanduser("~/.insightface"),
                               allowed_modules=["detection", "recognition"], providers=providers)
            app.prepare(ctx_id=0 if providers[0] == "CUDAExecutionProvider" else -1,
                        det_size=(640, 640))
        self.app = app
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="face-id")
        self._future = None
        self._future_generation = None
        self._generation = 0
        self.last_infer_time = 0.0
        self.recognized_user_id = None
        self.last_embedding = None
        self.last_face_crop = None
        self.last_match_distance = None
        self.identity_locked = False
        self.pending_identity_active = False

    @staticmethod
    def _primary_face(faces, width, height):
        def score(face):
            x1, y1, x2, y2 = np.asarray(face.bbox, dtype=float)
            area = max(0.0, x2-x1) * max(0.0, y2-y1)
            cx, cy = (x1+x2)/2.0, (y1+y2)/2.0
            dx = (cx-width/2.0)/max(width/2.0, 1.0)
            dy = (cy-height/2.0)/max(height/2.0, 1.0)
            return area * max(0.25, 1.0-0.35*np.hypot(dx, dy))
        return max(faces, key=score)

    def _infer(self, face_crop_bgr):
        h, w = face_crop_bgr.shape[:2]
        pad_y, pad_x = max(24, int(h*0.45)), max(24, int(w*0.45))
        image = cv2.copyMakeBorder(face_crop_bgr, pad_y, pad_y, pad_x, pad_x,
                                   cv2.BORDER_REFLECT_101)
        faces = self.app.get(image)
        if not faces:
            return None
        face = self._primary_face(faces, image.shape[1], image.shape[0])
        embedding = np.asarray(face.normed_embedding, dtype=np.float64)
        if embedding.size == 0 or not np.all(np.isfinite(embedding)):
            return None
        x1, y1, x2, y2 = np.asarray(face.bbox, dtype=int)
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(image.shape[1], x2), min(image.shape[0], y2)
        detected_crop = image[y1:y2, x1:x2]
        if detected_crop.size == 0:
            detected_crop = face_crop_bgr.copy()
        return embedding, detected_crop

    def _clear_identity(self):
        self.recognized_user_id = None
        self.last_embedding = None
        self.last_face_crop = None
        self.last_match_distance = None
        self.identity_locked = False

    def reset(self):
        # Old slow results can finish, but generation validation prevents applying them
        # to the next tracked person.
        self._generation += 1
        self.last_infer_time = 0.0
        self._clear_identity()

    def maybe_update(self, face_crop_bgr, now, eye_points=None):
        del eye_points  # buffalo_l performs its own five-point alignment.
        if not self.library.enabled:
            return None
        if self._future is not None and self._future.done():
            future, generation = self._future, self._future_generation
            self._future = None
            self._future_generation = None
            try:
                result = future.result()
            except Exception as exc:
                print(f"[FaceID] buffalo_l异步推理失败，本次结果丢弃: {exc}")
                result = None
            if generation == self._generation:
                if result is None:
                    self._clear_identity()
                else:
                    embedding, detected_crop = result
                    user_id, distance = self.library.match(embedding)
                    self.recognized_user_id = user_id
                    self.last_embedding = embedding
                    self.last_face_crop = detected_crop
                    self.last_match_distance = distance
                    self.identity_locked = user_id is not None
        if face_crop_bgr is None or face_crop_bgr.size == 0:
            self._generation += 1
            self._clear_identity()
            return None
        if (self._future is None and
                now-self.last_infer_time >= user_library.RECOGNITION_INFER_INTERVAL_SECONDS):
            self.last_infer_time = now
            self._future_generation = self._generation
            self._future = self._executor.submit(self._infer, face_crop_bgr.copy())
        return self.recognized_user_id

    def close(self):
        self._generation += 1
        self._executor.shutdown(wait=False, cancel_futures=True)

