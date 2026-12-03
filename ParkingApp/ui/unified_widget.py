# ui/unified_widget.py
"""
فرم یکپارچه ورود/خروج با دوربین و کارت‌خوان
"""

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QFrame, QGroupBox, QMessageBox,
    QFileDialog, QApplication, QProgressBar, QLineEdit, QComboBox, QSizePolicy
)
from PyQt5.QtCore import Qt, pyqtSignal, QTimer, QThread
from PyQt5.QtGui import QImage, QPixmap
import cv2
from datetime import datetime
import sys, os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plate_utils import IranianPlate
from alpr.engine import ALPREngine
from ui.camera_worker import CameraWorker
from alpr.worker import ALPRWorker
from rfid import RFIDIntegration
from utils import to_shamsi

class UnifiedWidget(QWidget):
    """فرم یکپارچه ورود/خروج"""

    car_entered = pyqtSignal(dict)
    car_exited = pyqtSignal(dict)

    def __init__(self, database, rfid, operator_name="admin"):
        super().__init__()
        self.db = database
        self.operator_name = operator_name
        self.camera_active = False
        self.capture = None  # برای سازگاری با بخش‌های قدیمی؛ مدیریت دوربین با CameraWorker است
        self.camera_worker = None
        self.cam_timer = None
        self.current_frame = None
        self.alpr_worker = None
        self._alpr_busy = False
        self._alpr_pending = None
        self._request_generation = 0
        self._active_request_id = 0
        self._active_request_card = None
        self._active_request_mode = None
        self._display_bbox = None
        self._display_plate = None
        # پس از تشخیص معتبر پلاک، آخرین فریم به همراه کادر سبز ثابت می‌ماند
        # تا تراکنش ورود توسط اپراتور تعیین تکلیف شود.
        self.camera_frozen = False
        self.frozen_frame = None
        self._plate_retry_timer = QTimer(self)
        self._plate_retry_timer.setInterval(1200)
        self._plate_retry_timer.timeout.connect(self._retry_live_scan)
        self._request_generation += 1
        self._alpr_pending = None
        self._plate_retry_timer.stop()
        self._display_bbox = None
        self._display_plate = None
        self.current_card = None
        self.current_plate = None
        self.card_info = None
        self.mode = None  # 'entry' یا 'exit'

        # ===== ALPR =====
        self.alpr_engine = ALPREngine(mock_mode=False)

        # ===== RFID =====
        self.rfid = rfid
        self.rfid.card_scanned.connect(self.on_card_scanned)

        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(20, 20, 20, 20)

        # ===== عنوان =====
        title = QLabel("🚦 ورود/خروج یکپارچه")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-size: 24px; font-weight: bold; color: #2c3e50; padding: 10px;")
        layout.addWidget(title)

        # ===== ردیف اصلی =====
        main_row = QHBoxLayout()
        main_row.setSpacing(20)

        # ===== بخش چپ: دوربین =====
        camera_group = QGroupBox("📷 دوربین")
        camera_group.setStyleSheet("""
            QGroupBox {
                font-size: 14px; font-weight: bold;
                border: 2px solid #3498db; border-radius: 10px;
                padding: 15px; padding-top: 30px;
                background-color: white;
            }
            QGroupBox::title { left: 15px; padding: 5px 15px; background-color: #3498db; color: white; border-radius: 5px; }
        """)
        camera_layout = QVBoxLayout()

        self.camera_label = QLabel()
        self.camera_label.setFixedSize(400, 300)
        self.camera_label.setAlignment(Qt.AlignCenter)
        self.camera_label.setStyleSheet("""
            QLabel {
                background-color: #1a1a1a;
                color: #95a5a6;
                border: 2px solid #34495e;
                border-radius: 8px;
                font-size: 16px;
                font-weight: bold;
            }
        """)
        self.camera_label.setText("📷 دوربین خاموش است\n\nبرای شروع کلیک کنید")
        camera_layout.addWidget(self.camera_label)

        # دکمه‌های دوربین
        cam_btn_layout = QHBoxLayout()

        self.start_btn = QPushButton("▶️ شروع")
        self.start_btn.clicked.connect(self.start_camera)
        self.start_btn.setStyleSheet(
            "background-color: #27ae60; color: white; padding: 8px 20px; border-radius: 5px; border: none;")

        self.stop_btn = QPushButton("⏹️ توقف")
        self.stop_btn.clicked.connect(self.stop_camera)
        self.stop_btn.setEnabled(False)
        self.stop_btn.setStyleSheet(
            "background-color: #e74c3c; color: white; padding: 8px 20px; border-radius: 5px; border: none;")

        self.upload_btn = QPushButton("📂 بارگذاری عکس")
        self.upload_btn.clicked.connect(self.upload_image)
        self.upload_btn.setStyleSheet(
            "background-color: #9b59b6; color: white; padding: 8px 20px; border-radius: 5px; border: none;")

        cam_btn_layout.addWidget(self.start_btn)
        cam_btn_layout.addWidget(self.stop_btn)
        cam_btn_layout.addWidget(self.upload_btn)
        camera_layout.addLayout(cam_btn_layout)

        # نوار پیشرفت داخل یک جایگاه با ارتفاع ثابت قرار می‌گیرد.
        # مخفی/نمایان شدن خود نوار نباید ارتفاع Layout دوربین را تغییر دهد.
        progress_slot = QWidget()
        progress_slot.setFixedHeight(15)
        progress_slot_layout = QHBoxLayout(progress_slot)
        progress_slot_layout.setContentsMargins(0, 0, 0, 0)
        progress_slot_layout.setSpacing(0)

        self.scan_progress = QProgressBar()
        self.scan_progress.setFixedHeight(15)
        self.scan_progress.setMaximumHeight(15)
        self.scan_progress.setTextVisible(False)
        self.scan_progress.setVisible(False)
        progress_slot_layout.addWidget(self.scan_progress)
        camera_layout.addWidget(progress_slot)

        camera_group.setLayout(camera_layout)
        # عرض قاب دوربین را مستقل از تغییر متن‌ها و اندازه hint پنل اطلاعات ثابت نگه می‌داریم.
        # ارتفاع آزاد می‌ماند تا با اندازه پنجره سازگار باشد.
        camera_group.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        camera_group_width = camera_group.sizeHint().width()
        camera_group.setMinimumWidth(camera_group_width)
        camera_group.setMaximumWidth(camera_group_width)
        main_row.addWidget(camera_group, 0)

        # ===== بخش راست: اطلاعات =====
        info_group = QGroupBox("🎫 اطلاعات کارت و خودرو")
        info_group.setStyleSheet("""
            QGroupBox {
                font-size: 14px; font-weight: bold;
                border: 2px solid #c8a45c; border-radius: 10px;
                padding: 15px; padding-top: 30px;
                background-color: white;
            }
            QGroupBox::title { left: 15px; padding: 5px 15px; background-color: #c8a45c; color: white; border-radius: 5px; }
        """)
        info_layout = QVBoxLayout()
        info_layout.setSpacing(10)

        # وضعیت کارت
        self.card_status_label = QLabel("📇 وضعیت کارت: منتظر کارت...")
        self.card_status_label.setStyleSheet("font-size: 14px; padding: 5px;")
        info_layout.addWidget(self.card_status_label)

        # شماره کارت
        self.card_number_label = QLabel("🆔 شماره کارت: ---")
        self.card_number_label.setStyleSheet("font-size: 14px; padding: 5px;")
        info_layout.addWidget(self.card_number_label)

        # پلاک
        self.plate_label = QLabel("🚗 پلاک: ---")
        self.plate_label.setStyleSheet("font-size: 14px; padding: 5px;")
        info_layout.addWidget(self.plate_label)

        # زمان ورود
        self.entry_time_label = QLabel("⏰ زمان ورود: ---")
        self.entry_time_label.setStyleSheet("font-size: 14px; padding: 5px;")
        info_layout.addWidget(self.entry_time_label)

        # مدت توقف
        self.duration_label = QLabel("⏱️ مدت توقف: ---")
        self.duration_label.setStyleSheet("font-size: 14px; padding: 5px;")
        info_layout.addWidget(self.duration_label)

        # هزینه
        self.cost_label = QLabel("💰 هزینه: ---")
        self.cost_label.setStyleSheet(
            "font-size: 18px; font-weight: bold; color: #e74c3c; padding: 10px; background-color: #fadbd8; border-radius: 5px;")
        info_layout.addWidget(self.cost_label)

        # ===== ورود دستی پلاک =====
        manual_group = QGroupBox("✏️ ورود دستی پلاک")
        manual_group.setStyleSheet("""
            QGroupBox {
                font-size: 14px; font-weight: bold;
                border: 2px solid #f39c12; border-radius: 10px;
                padding: 10px; padding-top: 25px;
                background-color: white;
            }
            QGroupBox::title { left: 15px; padding: 5px 15px; background-color: #f39c12; color: white; border-radius: 5px; }
        """)
        manual_layout = QHBoxLayout()  # ← تغییر از QVBoxLayout به QHBoxLayout
        manual_layout.setSpacing(10)

        # ===== استایل فیلدها =====
        field_style = """
            QLineEdit {
                font-size: 18px; font-weight: bold; font-family: 'Tahoma';
                text-align: center; border: 2px solid #3498db;
                border-radius: 6px; padding: 6px;
                background-color: white; color: #2c3e50;
                min-width: 55px; max-width: 70px;
                min-height: 35px; max-height: 45px;
            }
            QLineEdit:focus {
                border: 2px solid #27ae60; background-color: #e8f8f5;
            }
        """

        # ===== دو رقم اول (part1) =====
        self.manual_part1 = QLineEdit()
        self.manual_part1.setPlaceholderText("۱۲")
        self.manual_part1.setMaxLength(2)
        self.manual_part1.setAlignment(Qt.AlignCenter)
        self.manual_part1.setStyleSheet(field_style)

        # ===== جداکننده =====
        sep1 = QLabel("│")
        sep1.setStyleSheet("font-size: 22px; color: #bdc3c7; font-weight: bold;")
        sep1.setAlignment(Qt.AlignCenter)

        # ===== حرف پلاک (انتخابی) =====
        self.manual_letter_combo = QComboBox()
        self.manual_letter_combo.addItems(IranianPlate.VALID_LETTERS)
        self.manual_letter_combo.setStyleSheet("""
            QComboBox {
                font-size: 14px; font-weight: bold; font-family: 'Tahoma';
                text-align: center; border: 2px solid #3498db;
                border-radius: 6px; padding: 6px;
                background-color: white; color: #2c3e50;
                min-width: 65px; max-width: 85px;
                min-height: 35px; max-height: 45px;
            }
            QComboBox:focus {
                border: 2px solid #27ae60; background-color: #e8f8f5;
            }
            QComboBox::drop-down {
                border: none;
                width: 18px;
            }
        """)

        # ===== جداکننده =====
        sep2 = QLabel("│")
        sep2.setStyleSheet("font-size: 22px; color: #bdc3c7; font-weight: bold;")
        sep2.setAlignment(Qt.AlignCenter)

        # ===== سه رقم وسط (part2) =====
        self.manual_part2 = QLineEdit()
        self.manual_part2.setPlaceholderText("۳۴۵")
        self.manual_part2.setMaxLength(3)
        self.manual_part2.setAlignment(Qt.AlignCenter)
        self.manual_part2.setStyleSheet(field_style)

        # ===== کلمه "ایران" =====
        iran_label = QLabel("ایران")
        iran_label.setAlignment(Qt.AlignCenter)
        iran_label.setStyleSheet("""
            font-size: 11px; color: white; font-weight: bold;
            background-color: #e74c3c; border: 2px solid white;
            border-radius: 5px; padding: 10px 6px;
            min-width: 40px;
        """)

        # ===== دو رقم آخر (part3) =====
        self.manual_part3 = QLineEdit()
        self.manual_part3.setPlaceholderText("۱۱")
        self.manual_part3.setMaxLength(2)
        self.manual_part3.setAlignment(Qt.AlignCenter)
        self.manual_part3.setStyleSheet(field_style)

        # ===== دکمه ثبت دستی (در همان سطر) =====
        self.manual_btn = QPushButton("📝 ثبت دستی")
        self.manual_btn.setStyleSheet("""
            QPushButton {
                background-color: #f39c12; color: white;
                padding: 8px 20px; border-radius: 6px;
                font-weight: bold; font-size: 13px; border: none;
                min-height: 40px;
            }
            QPushButton:hover { background-color: #e67e22; }
        """)
        self.manual_btn.clicked.connect(self.manual_entry)

        # ===== اضافه کردن به layout (همه در یک سطر) =====
        manual_layout.addWidget(self.manual_part1)
        manual_layout.addWidget(sep1)
        manual_layout.addWidget(self.manual_letter_combo)
        manual_layout.addWidget(sep2)
        manual_layout.addWidget(self.manual_part2)
        manual_layout.addWidget(iran_label)
        manual_layout.addWidget(self.manual_part3)
        manual_layout.addSpacing(10)  # ← فاصله بین فیلدها و دکمه
        manual_layout.addWidget(self.manual_btn)
        manual_layout.addStretch()

        manual_group.setLayout(manual_layout)
        info_layout.addWidget(manual_group)

        # دکمه‌های عملیاتی
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(10)

        self.entry_btn = QPushButton("✅ ثبت ورود")
        self.entry_btn.clicked.connect(self.confirm_entry)
        self.entry_btn.setEnabled(False)
        self.entry_btn.setStyleSheet("""
            QPushButton {
                background-color: #27ae60; color: white;
                padding: 15px; border-radius: 8px; font-weight: bold;
                border: none; font-size: 14px;
            }
            QPushButton:hover { background-color: #2ecc71; }
            QPushButton:disabled { background-color: #95a5a6; }
        """)

        self.exit_btn = QPushButton("✅ ثبت خروج")
        self.exit_btn.clicked.connect(self.confirm_exit)
        self.exit_btn.setEnabled(False)
        self.exit_btn.setStyleSheet("""
            QPushButton {
                background-color: #e74c3c; color: white;
                padding: 15px; border-radius: 8px; font-weight: bold;
                border: none; font-size: 14px;
            }
            QPushButton:hover { background-color: #c0392b; }
            QPushButton:disabled { background-color: #95a5a6; }
        """)

        self.clear_btn = QPushButton("🔄 پاک کردن")
        self.clear_btn.clicked.connect(self.clear_form)
        self.clear_btn.setStyleSheet("""
            QPushButton {
                background-color: #95a5a6; color: white;
                padding: 15px; border-radius: 8px; font-weight: bold;
                border: none; font-size: 14px;
            }
            QPushButton:hover { background-color: #7f8c8d; }
        """)

        btn_layout.addWidget(self.entry_btn)
        btn_layout.addWidget(self.exit_btn)
        btn_layout.addWidget(self.clear_btn)
        info_layout.addLayout(btn_layout)

        # وضعیت سیستم
        self.status_label = QLabel("🔄 آماده به کار...")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet("font-size: 12px; color: #7f8c8d; padding: 5px;")
        info_layout.addWidget(self.status_label)

        info_group.setLayout(info_layout)
        main_row.addWidget(info_group)

        layout.addLayout(main_row)

    # ======================== دوربین ========================

    def start_camera(self):
        """شروع دریافت فریم در نخ مستقل؛ هیچ عملیات خواندن دوربین در نخ رابط کاربری انجام نمی‌شود."""
        if self.camera_worker and self.camera_worker.isRunning():
            return
        try:
            camera_type = self.db.get_setting('camera_type', 'webcam')
            if camera_type == 'ip':
                ip = self.db.get_setting('camera_ip', '')
                port = self.db.get_setting('camera_port', '554')
                username = self.db.get_setting('camera_username', 'admin')
                password = self.db.get_setting('camera_password', '')
                rtsp_path = self.db.get_setting('camera_rtsp_path', '/Streaming/Channels/101')
                if not ip:
                    QMessageBox.warning(
                        self, "⚠️ خطا",
                        "آدرس IP دوربین در تنظیمات وارد نشده است!\\n"
                        "لطفاً تنظیمات دوربین را بررسی کنید."
                    )
                    return
                source = f"rtsp://{username}:{password}@{ip}:{port}{rtsp_path}"
                backend = cv2.CAP_FFMPEG
                is_ip = True
            else:
                source = int(self.db.get_setting('camera_index', '0'))
                backend = None
                is_ip = False

            self.camera_worker = CameraWorker(source, backend=backend, is_ip=is_ip)
            self.camera_worker.frame_ready.connect(self._on_camera_frame)
            self.camera_worker.camera_opened.connect(self._on_camera_opened)
            self.camera_worker.camera_error.connect(self._on_camera_error)
            self.camera_worker.start()
            self.start_btn.setEnabled(False)
            self.stop_btn.setEnabled(True)
            self.status_label.setText("🔄 در حال اتصال به دوربین...")
            self.status_label.setStyleSheet("font-size: 12px; color: #3498db; padding: 5px;")
        except Exception as e:
            QMessageBox.critical(self, "❌ خطا", str(e))

    def _on_camera_opened(self, opened, message):
        if opened:
            self.camera_active = True
            self.status_label.setText("🔴 دوربین فعال")
            self.status_label.setStyleSheet("font-size: 12px; color: #e74c3c; padding: 5px;")
        else:
            self.camera_active = False
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            QMessageBox.warning(self, "⚠️ خطای دوربین", message)

    def _on_camera_error(self, message):
        self.camera_active = False
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.status_label.setText("⚠️ ارتباط دوربین قطع شد")
        self.status_label.setStyleSheet("font-size: 12px; color: #e67e22; padding: 5px;")
        print(f"Camera error: {message}")

    def _on_camera_frame(self, frame):
        if frame is None or self.camera_frozen:
            return
        self.current_frame = frame
        shown = frame
        if self._display_bbox and self._display_plate:
            try:
                x, y, w, h = self._display_bbox
                shown = frame.copy()
                cv2.rectangle(shown, (x, y), (x + w, y + h), (0, 255, 0), 3)
                cv2.putText(shown, self._display_plate, (x, max(20, y - 10)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
            except Exception:
                shown = frame
        self.display_frame(shown)
        if self.current_card and self.mode == 'entry' and not self.current_plate:
            if not self._plate_retry_timer.isActive():
                self._plate_retry_timer.start()

    def update_camera(self):
        """برای سازگاری با کدهای قدیمی؛ دریافت فریم توسط CameraWorker انجام می‌شود."""
        return

    def _retry_live_scan(self):
        if (self.camera_active and not self.camera_frozen
                and self.current_card and self.mode == 'entry'
                and not self.current_plate and self.current_frame is not None):
            self.scan_plate(self.current_frame.copy(), request_source='live')

    def display_frame(self, frame):
        if frame is None:
            return
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        bytes_per_line = ch * w
        qt_img = QImage(rgb.data, w, h, bytes_per_line, QImage.Format_RGB888).copy()
        pix = QPixmap.fromImage(qt_img)
        self.camera_label.setPixmap(
            pix.scaled(self.camera_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )

    def stop_camera(self):
        self.camera_active = False
        if self._plate_retry_timer.isActive():
            self._plate_retry_timer.stop()
        worker = self.camera_worker
        if worker and worker.isRunning():
            worker.stop()
            if not worker.wait(3500):
                # از آزادسازی capture در نخ UI خودداری می‌کنیم؛ مالکیت آن با worker است.
                self.status_label.setText("⚠️ دوربین هنوز در حال بسته‌شدن است")
                return False
        self.camera_worker = None
        self.capture = None
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        if self.camera_frozen and self.frozen_frame is not None:
            # هنگام توقف دوربین نیز تصویر تشخیص‌شده تا تعیین تکلیف تراکنش باقی بماند.
            self.display_frame(self.frozen_frame)
        else:
            self.camera_label.clear()
            self.camera_label.setText("📷 دوربین خاموش است\\n\\nبرای شروع کلیک کنید")
        self.status_label.setText("🟢 دوربین غیرفعال")
        self.status_label.setStyleSheet("font-size: 12px; color: #27ae60; padding: 5px;")
        return True

    def upload_image(self):
        if self.camera_active:
            self.stop_camera()

        file_path, _ = QFileDialog.getOpenFileName(
            self, "انتخاب عکس پلاک", "",
            "Images (*.jpg *.jpeg *.png *.bmp);;All (*.*)"
        )
        if not file_path:
            return

        try:
            frame = cv2.imread(file_path)
            if frame is None:
                QMessageBox.warning(self, "⚠️ خطا", "فایل تصویر معتبر نیست")
                return

            self.current_frame = frame.copy()
            self.display_frame(frame)
            self._display_bbox = None
            self._display_plate = None
            self.scan_plate(frame.copy(), request_source='upload')
            self.status_label.setText("📂 عکس بارگذاری شد؛ در حال تشخیص پلاک...")

        except Exception as e:
            QMessageBox.critical(self, "❌ خطا", str(e))

    # ======================== RFID ========================

    def on_card_scanned(self, uid):
        """وقتی کارت RFID اسکن شد"""
        print(f"📇 کارت اسکن شد: {uid}")

        try:
            self.card_info = self.db.get_card_by_uid(uid)
            print(f"🔍 اطلاعات کارت: {self.card_info}")

            if not self.card_info:
                self.status_label.setText(f"❌ کارت {uid} در سیستم ثبت نشده است")
                self.status_label.setStyleSheet("font-size: 12px; color: #e74c3c; padding: 5px;")
                self.clear_form()
                return

            self._request_generation += 1
            self._alpr_pending = None
            self.camera_frozen = False
            self.frozen_frame = None
            self._display_bbox = None
            self._display_plate = None
            self.current_plate = None
            self.plate_label.setText("🚗 پلاک: ---")
            self.current_card = uid
            card_number = self.card_info['card_number']
            status = self.card_info['status']

            self.card_number_label.setText(f"🆔 شماره کارت: {card_number}")

            if status == 'active':
                # کارت آزاد است → ورود
                self.mode = 'entry'
                self.card_status_label.setText("📇 وضعیت: ✅ فعال (ورود)")
                self.card_status_label.setStyleSheet(
                    "font-size: 14px; padding: 5px; color: #27ae60; font-weight: bold;")
                self.entry_btn.setEnabled(False)
                self.exit_btn.setEnabled(False)
                self.status_label.setText("🔄 در حال تشخیص پلاک...")
                self.status_label.setStyleSheet("font-size: 12px; color: #3498db; padding: 5px;")

                # اگر دوربین روشن است، پلاک را تشخیص بده
                if self.current_frame is not None:
                    self.scan_plate(self.current_frame.copy(), request_source='live')
                if self.camera_active and not self.current_plate:
                    self._plate_retry_timer.start()
                else:
                    self.status_label.setText("📷 لطفاً دوربین را روشن کنید یا عکس بارگذاری کنید")
                    self.status_label.setStyleSheet("font-size: 12px; color: #f39c12; padding: 5px;")

            elif status == 'in_use':
                self._plate_retry_timer.stop()
                self._request_generation += 1
                self._alpr_pending = None
                # کارت در حال استفاده است → خروج
                self.mode = 'exit'
                self.card_status_label.setText("📇 وضعیت: 🔄 در حال استفاده (خروج)")
                self.card_status_label.setStyleSheet(
                    "font-size: 14px; padding: 5px; color: #f39c12; font-weight: bold;")

                plate = self.card_info.get('assigned_to')
                if plate:
                    self.current_plate = plate
                    self.plate_label.setText(f"🚗 پلاک: {plate}")
                    self.show_exit_info(plate)
                    self.exit_btn.setEnabled(True)
                    self.entry_btn.setEnabled(False)
                else:
                    self.status_label.setText("⚠️ کارت به خودرویی اختصاص ندارد")
                    self.status_label.setStyleSheet("font-size: 12px; color: #e74c3c; padding: 5px;")

            else:
                self.status_label.setText(f"⚠️ وضعیت کارت نامعتبر: {status}")
                self.status_label.setStyleSheet("font-size: 12px; color: #e74c3c; padding: 5px;")

        except Exception as e:
            print(f"❌ خطا: {e}")
            import traceback
            traceback.print_exc()
            self.status_label.setText(f"❌ خطا: {str(e)}")

    # ======================== تشخیص پلاک ========================

    def scan_plate(self, frame=None, request_source='live'):
        """ارسال تصویر به نخ مستقل تشخیص پلاک؛ فقط آخرین فریم در صف نگه داشته می‌شود."""
        if frame is None:
            if self.current_frame is None:
                return
            frame = self.current_frame.copy()
        if self.mode not in ('entry', None) or self.camera_frozen:
            return

        request = {
            "frame": frame.copy(),
            "generation": self._request_generation,
            "card": self.current_card,
            "mode": self.mode,
            "source": request_source,
        }
        if self._alpr_busy:
            self._alpr_pending = request
            return
        self._start_alpr_request(request)

    def _start_alpr_request(self, request):
        self._alpr_busy = True
        self._active_request_id = request["generation"]
        self._active_request_card = request["card"]
        self._active_request_mode = request["mode"]
        self.scan_progress.setVisible(True)
        self.scan_progress.setValue(30)

        self.alpr_worker = ALPRWorker(self.alpr_engine, request["frame"])
        self.alpr_worker.completed.connect(
            lambda results, req=request: self._on_alpr_completed(results, req)
        )
        self.alpr_worker.failed.connect(
            lambda message, req=request: self._on_alpr_failed(message, req)
        )
        self.alpr_worker.finished.connect(self._on_alpr_worker_finished)
        self.alpr_worker.start()

    def _request_is_current(self, request):
        return (
            request["generation"] == self._request_generation
            and request["card"] == self.current_card
            and request["mode"] == self.mode
        )

    def _on_alpr_completed(self, results, request):
        if not self._request_is_current(request):
            return
        self.scan_progress.setValue(80)
        if results:
            result = results[0]
            plate_text = result.plate
            if isinstance(plate_text, dict):
                plate_text = plate_text.get('text', '')
            plate_text = str(plate_text)
            persian_to_english = {
                '۰': '0', '۱': '1', '۲': '2', '۳': '3',
                '۴': '4', '۵': '5', '۶': '6', '۷': '7',
                '۸': '8', '۹': '9'
            }
            for p, e in persian_to_english.items():
                plate_text = plate_text.replace(p, e)
            plate_text = plate_text.replace(' ', '').replace('-', '')
            import re
            plate_text = re.sub(r'[^ابپتثجچحخدسصطعقلمنوهی0-9]', '', plate_text)
            print(f"🔍 پلاک تشخیص داده شد: {plate_text}")

            if len(plate_text) >= 8:
                part1, letter, part2, part3 = (
                    plate_text[0:2], plate_text[2:3],
                    plate_text[3:6], plate_text[6:8]
                )
                if (part1.isdigit() and part2.isdigit() and part3.isdigit()
                        and letter in IranianPlate.VALID_LETTERS):
                    self.current_plate = f"{part1}{letter}{part2}-{part3}"
                    self.plate_label.setText(f"🚗 پلاک: {self.current_plate}")
                    self._plate_retry_timer.stop()
                    if self.mode == 'entry':
                        self.entry_btn.setEnabled(True)
                        self.status_label.setText(f"✅ پلاک شناسایی شد: {self.current_plate}")
                        self.status_label.setStyleSheet(
                            "font-size: 12px; color: #27ae60; padding: 5px;"
                        )
                    try:
                        self._display_bbox = tuple(int(v) for v in result.bbox)
                        self._display_plate = self.current_plate

                        # همان فریمی را نگه می‌داریم که مدل روی آن پلاک را تشخیص داده؛
                        # بنابراین تصویر و کادر سبز با نتیجه تشخیص هم‌زمان هستند.
                        frozen = request["frame"].copy()
                        x, y, w, h = self._display_bbox
                        cv2.rectangle(frozen, (x, y), (x + w, y + h), (0, 255, 0), 3)
                        cv2.putText(frozen, self.current_plate, (x, max(20, y - 10)),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)

                        self.camera_frozen = True
                        self.frozen_frame = frozen.copy()
                        self.current_frame = request["frame"].copy()
                        self._alpr_pending = None
                        self._plate_retry_timer.stop()
                        self.display_frame(self.frozen_frame)
                        self.status_label.setText(
                            f"✅ پلاک شناسایی شد: {self.current_plate}؛ تصویر ثابت شد تا تأیید اپراتور"
                        )
                    except Exception as draw_error:
                        print(f"Overlay error: {draw_error}")
                else:
                    self.status_label.setText(f"⚠️ فرمت پلاک نامعتبر: {plate_text}")
                    self.status_label.setStyleSheet(
                        "font-size: 12px; color: #f39c12; padding: 5px;"
                    )
            else:
                self.status_label.setText(f"⚠️ پلاک تشخیص داده شد اما ناقص است: {plate_text}")
                self.status_label.setStyleSheet(
                    "font-size: 12px; color: #f39c12; padding: 5px;"
                )
        elif self.mode == 'entry':
            self.status_label.setText("⚠️ پلاکی تشخیص داده نشد! لطفاً دستی وارد کنید.")
            self.status_label.setStyleSheet(
                "font-size: 12px; color: #f39c12; padding: 5px;"
            )

    def _on_alpr_failed(self, message, request):
        if self._request_is_current(request):
            print(f"❌ خطا در تشخیص پلاک: {message}")
            self.status_label.setText(f"❌ خطا در تشخیص پلاک: {message}")

    def _on_alpr_worker_finished(self):
        self._alpr_busy = False
        self.scan_progress.setVisible(False)
        self.alpr_worker = None
        pending = self._alpr_pending
        self._alpr_pending = None
        if (pending and not self.camera_frozen
                and self._request_is_current(pending)):
            QTimer.singleShot(0, lambda req=pending: self._start_alpr_request(req))

    # ======================== ورود دستی ========================

    def manual_entry(self):
        """ورود دستی پلاک (چهار بخشی)"""
        # ===== دریافت مقادیر از فیلدهای جداگانه =====
        part1 = self.manual_part1.text().strip()
        letter = self.manual_letter_combo.currentText()
        part2 = self.manual_part2.text().strip()
        part3 = self.manual_part3.text().strip()

        # ===== اعتبارسنجی =====
        if not part1 or not part2:
            QMessageBox.warning(self, "⚠️ خطا", "لطفاً حداقل دو رقم اول و سه رقم وسط را وارد کنید!")
            return

        # ===== بررسی عددی بودن =====
        if not part1.isdigit():
            QMessageBox.warning(self, "⚠️ خطا", "دو رقم اول باید عدد باشد!")
            return

        if not part2.isdigit():
            QMessageBox.warning(self, "⚠️ خطا", "سه رقم وسط باید عدد باشد!")
            return

        if part3 and not part3.isdigit():
            QMessageBox.warning(self, "⚠️ خطا", "دو رقم آخر باید عدد باشد!")
            return

        # ===== ایجاد پلاک =====
        try:
            plate = IranianPlate(part1, letter, part2, part3)

            if plate.is_valid:
                self.current_plate = plate.full_plate
                self.plate_label.setText(f"🚗 پلاک: {self.current_plate}")

                if self.mode == 'entry':
                    self.entry_btn.setEnabled(True)
                    self.status_label.setText(f"✅ پلاک دستی ثبت شد: {self.current_plate}")
                    self.status_label.setStyleSheet("font-size: 12px; color: #27ae60; padding: 5px;")
                else:
                    QMessageBox.warning(self, "⚠️ خطا", "لطفاً ابتدا کارت را روی کارت‌خوان قرار دهید!")
            else:
                QMessageBox.warning(self, "⚠️ خطا", f"پلاک نامعتبر: {plate.full_plate}")

        except Exception as e:
            QMessageBox.critical(self, "❌ خطا", str(e))
            import traceback
            traceback.print_exc()
    # ======================== ورود ========================

    def confirm_entry(self):
        """تأیید ورود"""
        if not self.current_card or not self.current_plate:
            QMessageBox.warning(self, "⚠️ خطا", "اطلاعات کارت یا پلاک کامل نیست!")
            return

        try:
            card_number = self.card_info['card_number']

            # رزرو کارت
            self.db.reserve_card(card_number)

            # ثبت ورود
            plate = IranianPlate.from_full_plate(self.current_plate)
            plate_data = plate.to_dict()
            plate_data['operator_name'] = self.operator_name

            self.db.car_entry_with_card(plate_data, card_number)

            QMessageBox.information(
                self, "✅ ورود ثبت شد",
                f"🚗 پلاک: {self.current_plate}\n"
                f"🆔 کارت: {card_number}\n"
                f"⏰ زمان: {to_shamsi(datetime.now(), '%H:%M:%S')}"
            )

            self.car_entered.emit(plate_data)
            self.clear_form()
            self.rfid.reader.buzzer(5)  # بوق موفقیت

        except Exception as e:
            QMessageBox.critical(self, "❌ خطا", str(e))

    # ======================== خروج ========================

    def show_exit_info(self, plate):
        """نمایش اطلاعات خروج با نرخ ساعت اول و دوم"""
        try:
            cars = self.db.get_active_cars()
            for car in cars:
                if car['plate_number'] == plate:
                    entry_time = datetime.fromisoformat(car['entry_time'])
                    self.entry_time_label.setText(f"⏰ زمان ورود: {to_shamsi(entry_time, '%H:%M:%S')}")

                    duration = datetime.now() - entry_time
                    hours = duration.total_seconds() / 3600
                    minutes = int(duration.total_seconds() / 60)

                    if hours >= 1:
                        self.duration_label.setText(f"⏱️ مدت توقف: {hours:.1f} ساعت ({minutes} دقیقه)")
                    else:
                        self.duration_label.setText(f"⏱️ مدت توقف: {minutes} دقیقه")

                    # ===== محاسبه هزینه با نرخ ساعت اول و دوم =====
                    first_hour_rate = float(self.db.get_setting('first_hour_rate', '10000'))
                    next_hours_rate = float(self.db.get_setting('next_hours_rate', '5000'))
                    free_minutes = int(self.db.get_setting('free_minutes', '15'))
                    max_daily = float(self.db.get_setting('max_daily_cost', '50000'))

                    if minutes <= free_minutes:
                        cost = 0
                        self.cost_label.setText("💰 هزینه: 🎉 رایگان (کمتر از ۱۵ دقیقه)")
                    else:
                        if hours <= 1:
                            # فقط ساعت اول
                            cost = first_hour_rate
                            detail = f"ساعت اول: {first_hour_rate:,.0f}"
                        else:
                            # ساعت اول + ساعات بعدی
                            extra_hours = int(hours)
                            cost = first_hour_rate + (extra_hours * next_hours_rate)
                            detail = (
                                f"ساعت اول: {first_hour_rate:,.0f} + "
                                f"{extra_hours} ساعت بعدی: {extra_hours * next_hours_rate:,.0f}"
                            )

                        # بررسی سقف روزانه
                        if cost > max_daily:
                            cost = max_daily
                            detail += " (سقف روزانه)"

                        self.cost_label.setText(
                            f"💰 هزینه: {cost:,.0f} تومان\n"
                            f"({detail})"
                        )
                        self.cost_label.setStyleSheet("""
                            font-size: 16px;
                            font-weight: bold;
                            color: #e74c3c;
                            padding: 10px;
                            background-color: #fadbd8;
                            border-radius: 8px;
                        """)

                    self.status_label.setText(f"✅ خودرو با پلاک {plate} پیدا شد")
                    self.status_label.setStyleSheet("font-size: 12px; color: #27ae60; padding: 5px;")
                    return

            self.status_label.setText(f"❌ خودرو با پلاک {plate} در پارکینگ نیست")
            self.status_label.setStyleSheet("font-size: 12px; color: #e74c3c; padding: 5px;")

        except Exception as e:
            print(f"❌ خطا: {e}")
            import traceback
            traceback.print_exc()

    def confirm_exit(self):
        """تأیید خروج"""
        if not self.current_card or not self.current_plate:
            QMessageBox.warning(self, "⚠️ خطا", "اطلاعات کارت یا پلاک کامل نیست!")
            return

        try:
            card_number = self.card_info['card_number']

            reply = QMessageBox.question(
                self, "تأیید خروج",
                f"آیا از خروج خودرو {self.current_plate} اطمینان دارید؟",
                QMessageBox.Yes | QMessageBox.No
            )

            if reply == QMessageBox.Yes:
                result = self.db.car_exit_by_card(card_number, {
                    'operator_name': self.operator_name,
                    'payment_method': 'cash'
                })

                QMessageBox.information(
                    self, "✅ خروج موفق",
                    f"خروج ثبت شد\n\n"
                    f"🚗 پلاک: {self.current_plate}\n"
                    f"⏱️ مدت: {result['duration_hours']:.1f} ساعت\n"
                    f"💰 هزینه: {result['final_cost']:,.0f} تومان"
                )

                self.car_exited.emit(result)
                self.clear_form()
                self.rfid.reader.buzzer(5)  # بوق موفقیت

        except Exception as e:
            QMessageBox.critical(self, "❌ خطا", str(e))

    # ======================== فرم ========================

    def clear_form(self):
        """پاک کردن فرم و آزاد کردن تصویر دوربین برای تراکنش بعدی"""
        self.camera_frozen = False
        self.frozen_frame = None
        self._request_generation += 1
        self._alpr_pending = None
        self._plate_retry_timer.stop()
        self._display_bbox = None
        self._display_plate = None
        self.current_card = None
        self.current_plate = None
        self.card_info = None
        self.mode = None

        self.card_status_label.setText("📇 وضعیت کارت: منتظر کارت...")
        self.card_status_label.setStyleSheet("font-size: 14px; padding: 5px;")
        self.card_number_label.setText("🆔 شماره کارت: ---")
        self.plate_label.setText("🚗 پلاک: ---")
        self.entry_time_label.setText("⏰ زمان ورود: ---")
        self.duration_label.setText("⏱️ مدت توقف: ---")
        self.cost_label.setText("💰 هزینه: ---")
        self.entry_btn.setEnabled(False)
        self.exit_btn.setEnabled(False)

        # ===== پاک کردن فیلدهای دستی (چهار بخشی) =====
        if hasattr(self, 'manual_part1'):
            self.manual_part1.clear()
            self.manual_part2.clear()
            self.manual_part3.clear()
            self.manual_letter_combo.setCurrentIndex(0)
        # ==============================================

        self.status_label.setText("🔄 آماده به کار...")
        self.status_label.setStyleSheet("font-size: 12px; color: #7f8c8d; padding: 5px;")

    def closeEvent(self, event):
        if not self.stop_camera():
            event.ignore()
            return
        if self.alpr_worker and self.alpr_worker.isRunning():
            self.alpr_worker.wait(5000)
        event.accept()