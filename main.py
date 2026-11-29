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

from PySide6.QtCore import Qt, QTimer, QPointF
from PySide6.QtGui import QAction, QIcon, QPainter, QPen, QColor, QPolygonF, QPixmap, QPainterPath
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QSlider, QCheckBox, QSpinBox, QSystemTrayIcon, QMenu,
    QMessageBox, QFrame, QProgressBar, QColorDialog, QDialog, QLineEdit, QStyle, QStyleOptionSpinBox, QStyleOptionButton, QStackedWidget
)

RESOURCE_DIR = Path(__file__).resolve().parent
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else RESOURCE_DIR
CONFIG_PATH = APP_DIR / "settings.json"


THEME_DEFAULTS = {"accent": "#f48fbd", "background": "#141318", "panel": "#211e27"}

def blend(a, b, t):
    a, b = QColor(a), QColor(b)
    return QColor(*[round(x+(y-x)*t) for x,y in zip(a.getRgb()[:3], b.getRgb()[:3])]).name()

def contrast(c):
    rgb = [v/255 for v in QColor(c).getRgb()[:3]]
    lum = sum(w*(v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4) for w,v in zip((.2126,.7152,.0722),rgb))
    return "#141318" if lum > .179 else "#ffffff"

def load_settings():
    defaults = {"target_volume": 10, "restore_delay": 3, "enabled": False,
                "minimize_to_tray": True, "detector_mode": "tosu", "fade_down": 400, "fade_up": 600, "sound_enabled": True, "sound_volume": 8}
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        defaults.update(data)
    except Exception:
        pass
    theme = defaults.get("theme", {})
    if not isinstance(theme, dict): theme = {}
    defaults["theme"] = {k: QColor(theme.get(k, v)).name() if isinstance(theme.get(k,v), str) and QColor(theme.get(k,v)).isValid() else v for k,v in THEME_DEFAULTS.items()}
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


class CleanSpinBox(QSpinBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for part, direction, flag in (
            (QStyle.SubControl.SC_SpinBoxUp, -1, QSpinBox.StepEnabledFlag.StepUpEnabled),
            (QStyle.SubControl.SC_SpinBoxDown, 1, QSpinBox.StepEnabledFlag.StepDownEnabled),
        ):
            rect = self.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option, part, self)
            c = rect.center()
            panel = self.window().settings["theme"]["panel"]
            color = QColor(contrast(panel) if self.isEnabled() and self.stepEnabled() & flag else blend(panel, contrast(panel), .4))
            painter.setPen(QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline(QPolygonF([QPointF(c.x()-4,c.y()-direction*2), QPointF(c.x(),c.y()+direction*2), QPointF(c.x()+4,c.y()-direction*2)]))
        painter.end()


class CleanCheckBox(QCheckBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        c = rect.center()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(contrast(self.window().settings["theme"]["accent"])), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPolyline(QPolygonF([QPointF(c.x()-4,c.y()), QPointF(c.x()-1,c.y()+3), QPointF(c.x()+5,c.y()-4)]))
        painter.end()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("osu! Focus")
        self.setMinimumSize(520, 660)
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

        self.apply_theme()

    def apply_theme(self):
        a, b, p = (self.settings["theme"][k] for k in ("accent", "background", "panel"))
        fg = contrast(p)
        css = """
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
            QSlider { min-height: 28px; border: none; outline: none; background: transparent; }
            QSlider::groove:horizontal { height: 4px; background: #403747; border-radius: 2px; }
            QSlider::sub-page:horizontal { background: #df649e; border-radius: 2px; }
            QSlider::handle:horizontal { background: #f48fbd; width: 10px; margin: -10px 0; border-radius: 5px; }
            QSlider::handle:horizontal:hover { background: #ffd0e5; }
            QSlider::handle:horizontal:pressed { background: #ffffff; }
            QSlider:focus { border: none; outline: none; }
            QSpinBox { background: #292530; border: 1px solid #494050; border-radius: 8px; padding: 8px 26px 8px 9px; min-height: 22px; }
            QSpinBox:hover { border-color: #786276; }
            QSpinBox:focus { border-color: #e66ca5; }
            QSpinBox::up-button, QSpinBox::down-button { subcontrol-origin: border; width: 23px; height: 18px; background: #38313f; border: none; }
            QSpinBox::up-button { subcontrol-position: top right; margin: 2px 2px 0 0; border-top-right-radius: 6px; }
            QSpinBox::down-button { subcontrol-position: bottom right; margin: 0 2px 2px 0; border-bottom-right-radius: 6px; }
            QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: #594254; }
            QSpinBox::up-button:pressed, QSpinBox::down-button:pressed { background: #78546c; }
            QSpinBox::up-arrow, QSpinBox::down-arrow { image: none; width: 0px; height: 0px; }
            QCheckBox { spacing: 10px; min-height: 25px; }
            QCheckBox::indicator { width: 19px; height: 19px; border: 1px solid #75677b; border-radius: 5px; background: #292530; }
            QCheckBox::indicator:hover { border-color: #f48fbd; }
            QCheckBox::indicator:checked { background: #f48fbd; border: 1px solid #f48fbd; image: none; }
            QCheckBox:focus { border: 1px solid #76546b; border-radius: 5px; }
            QProgressBar { background: #39323f; border: none; border-radius: 3px; max-height: 6px; }
            QProgressBar::chunk { background: #e66ca5; border-radius: 3px; }
            QMenu { background: #211e27; color: #f3edf5; }
            QMenu::item:selected { background: #493344; }
        """
        colors = {"#f48fbd":a,"#141318":b,"#211e27":p,"#f3edf5":fg,
                  "#a9a0b2":blend(p,fg,.72),"#b6aabb":blend(p,fg,.8),
                  "#d95091":a,"#e66ca5":blend(a,fg,.15),"#df649e":a,
                  "#ffd0e5":blend(a,fg,.3),"#ffffff":fg,"#35303d":blend(p,fg,.12),
                  "#36303e":blend(p,fg,.13),"#484052":blend(p,fg,.22),
                  "#403747":blend(p,fg,.18),"#39323f":blend(p,fg,.15),
                  "#292530":blend(p,fg,.06),"#494050":blend(p,fg,.22),
                  "#38313f":blend(p,fg,.14),"#594254":blend(p,a,.35),
                  "#78546c":blend(p,a,.55),"#75677b":blend(p,fg,.4),
                  "#76546b":a,"#786276":a,"#493344":blend(p,a,.25)}
        import re
        css = re.sub(r"#[0-9a-fA-F]{6}", lambda m: colors.get(m.group().lower(),m.group()),css)
        css = css.replace("color: white;", "color: " + contrast(a) + ";")
        css += "QPushButton#secondary { color: " + fg + "; }"
        css += "QDialog { background: " + p + "; } QLineEdit { background: " + blend(p,fg,.08) + "; border: 1px solid " + blend(p,fg,.25) + "; border-radius: 6px; padding: 6px; }"
        self.setStyleSheet(css)
        self.update_logo(a)

    def update_logo(self, accent):
        # Render the original rounded-square waveform mark in the current theme.
        ratio = max(1.0, self.devicePixelRatioF())
        pixmap = QPixmap(round(48 * ratio), round(48 * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(48 / 128, 48 / 128)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(accent))
        painter.drawRoundedRect(2, 2, 124, 124, 32, 32)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(contrast(accent)), 5, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawEllipse(24, 24, 80, 80)
        path = QPainterPath(QPointF(31, 64))
        for x, y in ((48, 64), (57, 45), (70, 83), (80, 64), (97, 64)):
            path.lineTo(x, y)
        painter.drawPath(path)
        painter.end()
        self.logo.setPixmap(pixmap)

    def appearance(self):
        self.pages.setCurrentIndex(1)

    def build_appearance(self):
        dialog = QWidget()
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 12, 0, 0)
        heading = QLabel("Appearance"); heading.setObjectName("hero"); layout.addWidget(heading)
        layout.addWidget(QLabel("Customize your colors. Changes are saved immediately."))
        presets = QHBoxLayout()
        for color in ("#f48fbd", "#ff004f", "#a78bfa", "#60a5fa", "#34d399", "#fb923c", "#e5e7eb"):
            btn = QPushButton(); btn.setFixedSize(32,32); btn.setToolTip(color)
            btn.setStyleSheet(f"background: {color}; border-radius: 16px;")
            btn.clicked.connect(lambda checked=False,c=color: change("accent",c))
            presets.addWidget(btn)
        layout.addLayout(presets)
        fields = {}
        def change(key, value):
            if not re_hex(value): return
            self.settings["theme"][key] = value.lower()
            save_settings(self.settings)
            self.apply_theme()
            for k,(edit,swatch) in fields.items():
                c = self.settings["theme"][k]
                edit.setText(c); swatch.setStyleSheet(f"background: {c}; border: 1px solid #888888;")
        def re_hex(value):
            import re
            return bool(re.fullmatch(r"#[0-9a-fA-F]{6}",value))
        def pick(key):
            c = QColorDialog.getColor(QColor(self.settings["theme"][key]),dialog,"Choose color")
            if c.isValid(): change(key,c.name())
        for key,title in (("accent","Accent color"),("background","Background color"),("panel","Panel color")):
            row = QHBoxLayout(); row.addWidget(QLabel(title)); row.addStretch()
            edit = QLineEdit(self.settings["theme"][key]); edit.setFixedWidth(100)
            swatch = QPushButton(); swatch.setFixedSize(32,30)
            swatch.setToolTip("Open color picker")
            swatch.setStyleSheet(f"background: {edit.text()}; border: 1px solid #888888;")
            fields[key] = (edit,swatch)
            edit.editingFinished.connect(lambda k=key,e=edit: change(k,e.text()) if re_hex(e.text()) else e.setText(self.settings["theme"][k]))
            swatch.clicked.connect(lambda checked=False,k=key: pick(k))
            row.addWidget(edit); row.addWidget(swatch); layout.addLayout(row)
        reset = QPushButton("Reset to default"); reset.setObjectName("secondary")
        reset.clicked.connect(lambda: [change(k,v) for k,v in THEME_DEFAULTS.items()]); layout.addWidget(reset)
        layout.addStretch()
        done = QPushButton("Back to dashboard"); done.clicked.connect(lambda: self.pages.setCurrentIndex(0)); layout.addWidget(done)
        return dialog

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
        self.logo = QLabel(); self.logo.setFixedSize(48, 48); header.addWidget(self.logo)
        brand = QVBoxLayout(); brand.setSpacing(0)
        brand.addWidget(label("osu! focus", "hero")); brand.addWidget(label("Play without distractions."))
        header.addLayout(brand); header.addStretch(); header.addWidget(label("v1.0.4"))
        appearance = QPushButton("⚙"); appearance.setObjectName("secondary"); appearance.setFixedSize(40,40); appearance.setStyleSheet("font-size: 19pt; padding: 0px;"); appearance.setToolTip("Appearance settings"); appearance.setAccessibleName("Appearance settings"); appearance.clicked.connect(lambda: self.pages.setCurrentIndex(1-self.pages.currentIndex())); header.addWidget(appearance); layout.addLayout(header)
        self.pages = QStackedWidget(); layout.addWidget(self.pages, 1)
        dashboard = QWidget(); self.pages.addWidget(dashboard)
        layout = QVBoxLayout(dashboard); layout.setContentsMargins(0,0,0,0); layout.setSpacing(12)
        p = panel()
        self.enabled = CleanCheckBox("Automatically lower Discord during gameplay"); self.enabled.setChecked(bool(self.settings["enabled"]))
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
            col = QVBoxLayout(); col.addWidget(label(title)); control = CleanSpinBox(); control.setRange(0,maximum); control.setSuffix(suffix); control.setSingleStep(50 if key != "restore_delay" else 1); control.setValue(self.settings[key]); control.valueChanged.connect(lambda value,k=key:self.update_setting(k,value)); col.addWidget(control); row.addLayout(col,1)
            if key == "restore_delay": self.delay = control
        sp.addLayout(row)
        layout.addWidget(label("NOTIFICATIONS", "section")); np = panel()
        row = QHBoxLayout(); sound = CleanCheckBox("Play notification sounds"); sound.setChecked(self.settings["sound_enabled"]); sound.toggled.connect(lambda value:self.update_setting("sound_enabled",value)); row.addWidget(sound); row.addStretch()
        preview = QPushButton("Preview sounds"); preview.setObjectName("secondary"); preview.clicked.connect(self.preview_sounds); row.addWidget(preview); np.addLayout(row)
        row = QHBoxLayout(); row.addWidget(label("Ping volume")); row.addStretch(); sv = label(f'{self.settings["sound_volume"]}%'); row.addWidget(sv); np.addLayout(row)
        slider = QSlider(Qt.Horizontal); slider.setRange(0,100); slider.setValue(self.settings["sound_volume"]); slider.valueChanged.connect(lambda v:(sv.setText(f"{v}%"),self.update_setting("sound_volume",v))); np.addWidget(slider)
        row = QHBoxLayout(); self.test_button = QPushButton("Test duck"); self.test_button.clicked.connect(self.test_duck); row.addWidget(self.test_button)
        self.restore_button = QPushButton("Restore volume"); self.restore_button.setObjectName("secondary"); self.restore_button.clicked.connect(self.restore_now); row.addWidget(self.restore_button); layout.addLayout(row)
        layout.addStretch(); layout.addWidget(label("Minimizes to tray  ·  Keep tosu running  ·  Windows"))
        self.pages.addWidget(self.build_appearance())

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