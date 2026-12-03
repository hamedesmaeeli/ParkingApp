# alpr/worker.py
"""اجرای موتور تشخیص پلاک خارج از نخ رابط کاربری."""
from PyQt5.QtCore import QThread, pyqtSignal


class ALPRWorker(QThread):
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, engine, frame, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.frame = frame

    def run(self):
        try:
            results = self.engine.process(self.frame)
            self.completed.emit(results)
        except Exception as exc:
            self.failed.emit(str(exc))
