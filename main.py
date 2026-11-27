import sys
import time
import json
import math
import wave
import struct
import tempfile
import winsound
from pathlib import Path
from dataclasses import dataclass

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QSlider, QCheckBox, QSpinBox, QSystemTrayIcon, QMenu,
    QMessageBox, QFrame, QProgressBar
)

RESOURCE_DIR = Path(__file__).resolve().parent
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else RESOURCE_DIR
CONFIG_PATH = APP_DIR / "settings.json"


def load_settings():
    defaults = {"target_volume": 10, "restore_delay": 3, "enabled": False,
                "minimize_to_tray": True, "detector_mode": "tosu", "fade_down": 400, "fade_up": 600, "sound_enabled": True, "sound_volume": 8}
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        defaults.update(data)
    except Exception:
        pass
    return defaults


def save_settings(settings):
    CONFIG_PATH.write_text(json.dumps(settings, indent=2), encoding="utf-8")


class DiscordVolume:
    def __init__(self, settings):
        self.settings = settings
        self.original = None
        self.volume = None
        self.phase = "idle"
        self.timer = QTimer()
        self.timer.setInterval(15)
        self.timer.timeout.connect(self.advance)
        self.sound_dir = tempfile.TemporaryDirectory()

    def _find_discord(self):
        from pycaw.pycaw import AudioUtilities
        for session in AudioUtilities.GetAllSessions():
            try:
                if session.Process and session.Process.name().lower() in (
                    "discord.exe", "discordcanary.exe", "discordptb.exe"):
                    return session.SimpleAudioVolume
            except Exception:
                continue
        return None

    def current_percent(self):
        try:
            v = self.volume if self.volume is not None else self._find_discord()
            return round(v.GetMasterVolume()*100) if v is not None else None
        except Exception:
            return None

    def ping(self, up):
        if not self.settings["sound_enabled"] or not self.settings["sound_volume"]:
            return
        try:
            path = str(Path(self.sound_dir.name) / ("up.wav" if up else "down.wav"))
            winsound.PlaySound(None, 0)
            rate = 22050
            freq = 880 if up else 440
            amp = self.settings["sound_volume"] / 100
            with wave.open(path, "wb") as w:
                w.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                w.writeframes(b"".join(struct.pack("<h", int(32767*amp*math.sin(2*math.pi*freq*i/rate)*min(1,i/100)*math.exp(-5*i/(rate*.12)))) for i in range(int(rate*.12))))
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except Exception:
            pass

    def fade(self, target, duration, phase, notify=True):
        self.start = self.volume.GetMasterVolume()
        self.target = target
        self.started = time.monotonic()
        self.duration = duration / 1000
        self.phase = phase
        if notify and abs(self.start-target) > .001:
            self.ping(phase == "raising")
        self.timer.start()
        self.advance()

    def advance(self):
        try:
            t = min(1, (time.monotonic()-self.started)/self.duration) if self.duration else 1
            eased = t*t*(3-2*t)
            self.volume.SetMasterVolume(self.start+(self.target-self.start)*eased, None)
            if t >= 1:
                self.timer.stop()
                if self.phase == "raising":
                    self.original = self.volume = None
                    self.phase = "idle"
                else:
                    self.phase = "lowered"
        except Exception:
            self.timer.stop()
            self.phase = "error"

    def duck(self, target_percent, notify=True):
        try:
            if self.original is None:
                self.volume = self._find_discord()
                if self.volume is None:
                    return False, "Discord audio session not found."
                self.original = self.volume.GetMasterVolume()
            self.fade(min(self.original, target_percent/100), self.settings["fade_down"], "lowering", notify)
            return True, "Lowering Discord volume"
        except Exception as exc:
            return False, str(exc)

    def restore(self, immediate=False):
        if self.original is None:
            return True, "Discord volume unchanged."
        if self.phase == "raising" and not immediate:
            return True, "Restoring Discord volume"
        try:
            if immediate:
                self.timer.stop()
                self.volume.SetMasterVolume(self.original, None)
                self.original = self.volume = None
                self.phase = "idle"
            else:
                self.fade(self.original, self.settings["fade_up"], "raising")
            return True, "Restoring Discord volume"
        except Exception as exc:
            return False, str(exc)

    @property
    def is_ducked(self):
        return self.original is not None


class OsuDetector:
    def __init__(self):
        self.last_reason = "Connecting to tosu..."
        self.active = False
        self.last_check = 0

    def is_gameplay(self):
        import urllib.request

        now = time.monotonic()

        if now - self.last_check < 0.25:
            return self.active

        self.last_check = now

        try:
            with urllib.request.urlopen(
                "http://127.0.0.1:24050/json",
                timeout=0.15
            ) as response:
                data = json.loads(response.read())

            state = data["menu"]["state"]
            self.active = int(state) == 2

            self.last_reason = (
                "Playing a map" if self.active
                else f"Not playing (state: {state})"
            )

        except Exception:
            self.active = False
            self.last_reason = "Waiting for tosu..."

        return self.active


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("osu! Focus")
        self.setMinimumSize(480, 570)
        self.setWindowIcon(QIcon(str(RESOURCE_DIR / "focus.ico")))
        self.settings = load_settings()
        self.audio = DiscordVolume(self.settings)
        self.detector = OsuDetector()
        self.was_active = False
        self.manual_test = False
        self.restore_at = None
        self.last_status = ""
        self._build_ui()
        self._build_tray()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(250)

        self.setStyleSheet("""
            QWidget { color: #f3edf5; font-family: Segoe UI; font-size: 10pt; }
            QMainWindow, QWidget#central { background: #141318; }
            QLabel#muted { color: #a9a0b2; font-size: 9pt; }
            QLabel#hero { font-size: 24pt; font-weight: 700; }
            QLabel#section { color: #b6aabb; font-size: 9pt; font-weight: 700; }
            QLabel#accent { color: #f48fbd; font-size: 19pt; font-weight: 700; }
            QFrame#panel { background: #211e27; border: 1px solid #35303d; border-radius: 14px; }
            QPushButton { background: #d95091; color: white; border: 0; border-radius: 9px; padding: 10px 15px; font-weight: 600; }
            QPushButton:hover { background: #e66ca5; }
            QPushButton#secondary { background: #36303e; }
            QPushButton#secondary:hover { background: #484052; }
            QSlider::groove:horizontal { height: 6px; background: #39323f; border-radius: 3px; }
            QSlider::sub-page:horizontal { background: #e66ca5; border-radius: 3px; }
            QSlider::handle:horizontal { background: #f48fbd; width: 16px; margin: -5px 0; border-radius: 8px; }
            QSpinBox { background: #302b37; border: 1px solid #494050; border-radius: 7px; padding: 7px; }
            QCheckBox { spacing: 8px; }
            QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #65566b; border-radius: 5px; background: #302b37; }
            QCheckBox::indicator:checked { background: #d95091; border: 4px solid #f48fbd; }
            QProgressBar { background: #39323f; border: none; border-radius: 3px; max-height: 6px; }
            QProgressBar::chunk { background: #e66ca5; border-radius: 3px; }
            QMenu { background: #211e27; color: #f3edf5; }
            QMenu::item:selected { background: #493344; }
        """)

    def _build_ui(self):
        central = QWidget(objectName="central")
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        def label(text, name="muted"):
            w = QLabel(text); w.setObjectName(name); return w
        def panel():
            f = QFrame(); f.setObjectName("panel")
            p = QVBoxLayout(f); p.setContentsMargins(16, 14, 16, 14); p.setSpacing(10)
            layout.addWidget(f); return p
        header = QHBoxLayout()
        logo = QLabel(); logo.setPixmap(self.windowIcon().pixmap(48, 48)); header.addWidget(logo)
        brand = QVBoxLayout(); brand.setSpacing(0)
        brand.addWidget(label("osu! focus", "hero")); brand.addWidget(label("Play without distractions."))
        header.addLayout(brand); header.addStretch(); header.addWidget(label("v0.4")); layout.addLayout(header)
        p = panel()
        self.enabled = QCheckBox("Automation enabled"); self.enabled.setChecked(bool(self.settings["enabled"]))
        self.enabled.stateChanged.connect(self.toggle_enabled); p.addWidget(self.enabled)
        row = QHBoxLayout(); left = QVBoxLayout(); right = QVBoxLayout()
        left.addWidget(label("ACTIVITY", "section")); self.status = QLabel("Waiting for osu!lazer"); self.status.setWordWrap(True); left.addWidget(self.status)
        self.detail = label("Detection: tosu"); self.detail.setWordWrap(True); left.addWidget(self.detail)
        right.addWidget(label("DISCORD VOLUME", "section")); self.discord = label("—", "accent"); right.addWidget(self.discord)
        row.addLayout(left, 3); row.addLayout(right, 2); p.addLayout(row)
        self.meter = QProgressBar(); self.meter.setRange(0,100); self.meter.setTextVisible(False); p.addWidget(self.meter)
        layout.addWidget(label("AUDIO SETTINGS", "section")); sp = panel()
        row = QHBoxLayout(); row.addWidget(QLabel("Gameplay volume")); row.addStretch()
        self.volume_value = label(f'{self.settings["target_volume"]}%', "accent"); row.addWidget(self.volume_value); sp.addLayout(row)
        self.volume_slider = QSlider(Qt.Horizontal); self.volume_slider.setRange(0,100); self.volume_slider.setValue(int(self.settings["target_volume"])); self.volume_slider.valueChanged.connect(self.volume_changed); sp.addWidget(self.volume_slider)
        row = QHBoxLayout()
        for key, title, maximum, suffix in [("fade_down","Fade down",5000," ms"),("fade_up","Fade up",5000," ms"),("restore_delay","Restore delay",30," sec")]:
            col = QVBoxLayout(); col.addWidget(label(title)); control = QSpinBox(); control.setRange(0,maximum); control.setSuffix(suffix); control.setValue(self.settings[key]); control.valueChanged.connect(lambda value,k=key:self.update_setting(k,value)); col.addWidget(control); row.addLayout(col,1)
            if key == "restore_delay": self.delay = control
        sp.addLayout(row)
        layout.addWidget(label("NOTIFICATIONS", "section")); np = panel()
        row = QHBoxLayout(); sound = QCheckBox("Notification sounds"); sound.setChecked(self.settings["sound_enabled"]); sound.toggled.connect(lambda value:self.update_setting("sound_enabled",value)); row.addWidget(sound); row.addStretch()
        preview = QPushButton("Preview sounds"); preview.setObjectName("secondary"); preview.clicked.connect(self.preview_sounds); row.addWidget(preview); np.addLayout(row)
        row = QHBoxLayout(); row.addWidget(label("Ping volume")); row.addStretch(); sv = label(f'{self.settings["sound_volume"]}%'); row.addWidget(sv); np.addLayout(row)
        slider = QSlider(Qt.Horizontal); slider.setRange(0,100); slider.setValue(self.settings["sound_volume"]); slider.valueChanged.connect(lambda v:(sv.setText(f"{v}%"),self.update_setting("sound_volume",v))); np.addWidget(slider)
        row = QHBoxLayout(); self.test_button = QPushButton("Test duck"); self.test_button.clicked.connect(self.test_duck); row.addWidget(self.test_button)
        self.restore_button = QPushButton("Restore volume"); self.restore_button.setObjectName("secondary"); self.restore_button.clicked.connect(self.restore_now); row.addWidget(self.restore_button); layout.addLayout(row)
        layout.addStretch(); layout.addWidget(label("Minimizes to tray  ·  Keep tosu running  ·  Windows"))

    def _build_tray(self):
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(self.windowIcon())
        self.tray.setToolTip("osu! Focus")
        menu = QMenu()
        show_action = QAction("Open osu! Focus", self)
        show_action.triggered.connect(self.showNormal)
        restore_action = QAction("Restore Discord volume", self)
        restore_action.triggered.connect(self.restore_now)
        quit_action = QAction("Exit", self)
        quit_action.triggered.connect(self.quit_app)
        menu.addAction(show_action)
        menu.addAction(restore_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.showNormal()
                                    if reason == QSystemTrayIcon.DoubleClick else None)
        self.tray.show()

    def update_setting(self, key, value):
        self.settings[key] = value
        save_settings(self.settings)

    def preview_sounds(self):
        self.audio.ping(False)
        QTimer.singleShot(350, lambda: self.audio.ping(True))

    def toggle_enabled(self, state):
        self.manual_test = False
        self.settings["enabled"] = bool(state)
        save_settings(self.settings)
        if not self.settings["enabled"]:
            self.restore_now()

    def volume_changed(self, value):
        self.settings["target_volume"] = value
        self.volume_value.setText(f"{value}%")
        save_settings(self.settings)
        if self.audio.phase in ("lowering", "lowered"):
            self.audio.duck(value, notify=False)

    def delay_changed(self, value):
        self.settings["restore_delay"] = value
        save_settings(self.settings)

    def test_duck(self):
        self.manual_test = True
        ok, message = self.audio.duck(self.volume_slider.value())
        self.set_status(message, "Test")
        if not ok:
            QMessageBox.warning(self, "osu! Focus", message)

    def restore_now(self):
        self.manual_test = False
        ok, message = self.audio.restore()
        self.restore_at = None
        self.set_status(message, "Ready")
        return ok

    def set_status(self, main, detail):
        self.status.setText(main)
        self.detail.setText(detail)

    def tick(self):
        active = self.detector.is_gameplay()
        if self.settings["enabled"] and active:
            self.manual_test = False
            self.restore_at = None
            if self.audio.phase in ("idle", "raising"):
                ok, msg = self.audio.duck(self.volume_slider.value())
                self.set_status(msg, self.detector.last_reason)
            else:
                self.set_status("Discord " + self.audio.phase, self.detector.last_reason)
        elif self.manual_test:
            pass
        elif self.settings["enabled"]:
            if self.was_active and self.audio.is_ducked:
                self.restore_at = time.monotonic() + self.delay.value()
            if self.restore_at is not None:
                remaining = self.restore_at - time.monotonic()
                if remaining <= 0:
                    self.restore_now()
                else:
                    self.set_status("Map ended", f"Restoring in {remaining:.1f} seconds")
            elif self.audio.phase == "raising":
                self.set_status("Restoring Discord", self.detector.last_reason)
            elif not self.audio.is_ducked:
                self.set_status("Monitoring", self.detector.last_reason)
        else:
            if self.audio.is_ducked and self.audio.phase != "raising":
                self.audio.restore()
            self.set_status("Automation disabled", self.detector.last_reason)

        vol = self.audio.current_percent()
        self.discord.setText(f"{vol}%" if vol is not None else "—")
        self.meter.setValue(vol if vol is not None else 0)
        self.was_active = active

    def closeEvent(self, event):
        if self.settings.get("minimize_to_tray", True) and self.tray.isVisible():
            event.ignore()
            self.hide()
        else:
            self.audio.restore(immediate=True)
            event.accept()

    def quit_app(self):
        self.audio.restore(immediate=True)
        self.tray.hide()
        QApplication.quit()


if __name__ == "__main__":
    if sys.platform != "win32":
        print("osu! Focus currently requires Windows 10/11.")
        sys.exit(1)
    import ctypes
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OsuFocus.Desktop.4")
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(RESOURCE_DIR / "focus.ico")))
    app.setQuitOnLastWindowClosed(False)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
