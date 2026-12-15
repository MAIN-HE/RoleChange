"""Video sink for one worker and a private, latest-frame-only preview."""

from contextlib import suppress
import mmap
import queue
import secrets
import struct
import threading
import time


class FrameError(Exception):
    """Only numeric error identifiers may cross the worker pipe."""

    def __init__(self, code, sdk_code=0):
        self.code, self.sdk_code = int(code), int(sdk_code)


class Preview:
    """A random mapping name travels via stdin; pixels never go to disk.

    The reader renews a 1s lease. A single writer sets the sequence odd
    during each copy. On Windows x64 the aligned fields below are atomic.
    """

    _MAX = 4 * 1024 * 1024
    _START = 24
    _u = struct.Struct("<I")
    _stamp = struct.Struct("<d")

    def __init__(self, name=None):
        self.name = name or "Local\\RoleChangePreview-" + secrets.token_hex(32)
        self._buf = mmap.mmap(-1, self._MAX + self._START, tagname=self.name)
        self._pending = queue.Queue(maxsize=1)
        self._thread = None

    def read(self):
        buf = self._buf
        now = time.monotonic()
        self._stamp.pack_into(buf, 0, now + 1)
        for _ in range(2):
            sequence, size = struct.unpack_from("<II", buf, 8)
            if sequence & 1 or not 0 < size <= self._MAX:
                continue
            if now - self._stamp.unpack_from(buf, 16)[0] > 1:
                return None
            frame = buf[self._START:self._START + size]
            if sequence == self._u.unpack_from(buf, 8)[0]:
                return frame
        return None

    def offer(self, rgb):
        if self._stamp.unpack_from(self._buf, 0)[0] <= time.monotonic():
            return
        if self._thread is None:
            self._thread = threading.Thread(target=self._encode, name="jpeg-preview", daemon=True)
            self._thread.start()
        with suppress(queue.Full):
            # The RGB conversion creates a new array, never a view on SDK storage.
            self._pending.put_nowait(rgb)

    def _encode(self):
        import cv2

        sequence = 0
        buf = self._buf
        while (frame := self._pending.get()) is not None:
            try:
                bgr = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
                ok, jpeg = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 88])
                if not ok or jpeg.nbytes > self._MAX:
                    continue
                self._u.pack_into(buf, 8, sequence + 1)
                buf[self._START:self._START + jpeg.nbytes] = jpeg.tobytes()
                self._u.pack_into(buf, 12, jpeg.nbytes)
                self._stamp.pack_into(buf, 16, time.monotonic())
                sequence = (sequence + 2) & 0xFFFFFFFF
                self._u.pack_into(buf, 8, sequence)
            except cv2.error:
                continue

    def close(self):
        if self._thread:
            with suppress(queue.Empty):
                self._pending.get_nowait()
            self._pending.put_nowait(None)
            self._thread.join()
        self._buf.close()


class RoleMediaOutput:
    """One named UnityCapture sender, letterbox once for both outputs."""

    def __init__(self, size, output_name, preview):
        import cv2
        import numpy as np
        import pyvirtualcam

        self._cv2, self._np, self._pyvirtualcam = cv2, np, pyvirtualcam
        self.size = size
        self._name = output_name
        self._camera = None
        self._preview = preview

    def send(self, rgb):
        source_height, source_width = rgb.shape[:2]
        if self._camera is None and source_height > source_width:
            self.size = tuple(reversed(self.size))
        width, height = self.size
        if (source_width, source_height) != self.size:
            scale = min(width / source_width, height / source_height)
            new_width, new_height = max(1, round(source_width * scale)), max(1, round(source_height * scale))
            scaled = self._cv2.resize(rgb, (new_width, new_height), interpolation=(
                self._cv2.INTER_AREA if scale < 1 else self._cv2.INTER_LINEAR))
            output = self._np.zeros((height, width, 3), dtype=self._np.uint8)
            left, top = (width - new_width) // 2, (height - new_height) // 2
            output[top:top + new_height, left:left + new_width] = scaled
            rgb = output
        try:
            if self._camera is None:
                from .devices import require_output
                require_output(self._name)
                camera = self._pyvirtualcam.Camera(width=width, height=height, fps=25,
                                                   device=self._name, backend="unitycapture")
                if camera.device != self._name:
                    camera.close()
                    raise RuntimeError("Unexpected camera")
                self._camera = camera
            self._camera.send(rgb)
        except Exception:
            raise FrameError(-8) from None
        self._preview.offer(rgb)

    def close(self):
        if self._camera is not None:
            camera, self._camera = self._camera, None
            with suppress(Exception):
                w, h = self.size
                camera.send(self._np.zeros((h, w, 3), dtype=self._np.uint8))
            camera.close()
