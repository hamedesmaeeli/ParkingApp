# ui/camera_worker.py
"""دریافت فریم دوربین در نخ مستقل از رابط کاربری."""
import time
import cv2
from PyQt5.QtCore import QThread, pyqtSignal


class CameraWorker(QThread):
    frame_ready = pyqtSignal(object)
    camera_opened = pyqtSignal(bool, str)
    camera_error = pyqtSignal(str)

    def __init__(self, source, backend=None, is_ip=False, parent=None):
        super().__init__(parent)
        self.source = source
        self.backend = backend
        self.is_ip = is_ip
        self._running = True

    def stop(self):
        self._running = False
        self.requestInterruption()

    def run(self):
        capture = None
        try:
            if self.is_ip and self.backend is not None:
                try:
                    capture = cv2.VideoCapture(
                        self.source, self.backend,
                        [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000,
                         cv2.CAP_PROP_READ_TIMEOUT_MSEC, 2000]
                    )
                except (TypeError, cv2.error):
                    capture = cv2.VideoCapture(self.source, self.backend)
            elif self.backend is not None:
                capture = cv2.VideoCapture(self.source, self.backend)
            else:
                capture = cv2.VideoCapture(self.source)

            if not capture.isOpened():
                self.camera_opened.emit(False, "اتصال به دوربین برقرار نشد.")
                return

            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            self.camera_opened.emit(True, "دوربین فعال است.")

            while self._running and not self.isInterruptionRequested():
                ok, frame = capture.read()
                if not ok or frame is None:
                    self.camera_error.emit("دریافت فریم از دوربین ناموفق بود.")
                    time.sleep(0.1)
                    continue
                self.frame_ready.emit(frame.copy())
        except Exception as exc:
            self.camera_error.emit(str(exc))
        finally:
            if capture is not None:
                capture.release()
