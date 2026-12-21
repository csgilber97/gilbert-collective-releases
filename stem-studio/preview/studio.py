"""Internal Qt workspace. The Windows launcher retains the classic editor as a fallback."""

import sys, json, sqlite3, threading, queue, subprocess, shutil
from pathlib import Path
from PySide6.QtWidgets import *
from PySide6.QtCore import Qt, QTimer, Signal, QRectF, QSize
from PySide6.QtGui import QPainter, QColor, QIcon, QPixmap
import numpy as np
import tools_audio as A
import studio_updates as U
import time
import studio_bus as bus
import model_store as models
from PySide6.QtCore import QSettings
import engine as E, batch as B
from timeline import Song, SR, rehearsal, write_new
from live_mix import LiveMix
from mastering_ui import MasteringPage
from downloader_ui import DownloaderPage

ROOT = Path.home() / "StemStudio"
STYLE = """
*{font-family:'Segoe UI','DejaVu Sans';font-size:13px;color:#e8edf4}
QWidget{background:#10141b}
QFrame#rail,QListWidget,QScrollArea,QPlainTextEdit,QLineEdit,QDoubleSpinBox,QComboBox{background:#191f29;border:1px solid #293340;border-radius:6px;padding:5px}
QListWidget::item{padding:10px;border-radius:5px}
QListWidget::item:selected{background:#21483f;color:#6ce4ad}
QPushButton{background:#252d39;border:1px solid #344051;border-radius:5px;padding:7px 10px}
QPushButton:hover{background:#334659}
QPushButton:checked,QPushButton#primary{background:#38ce89;color:#081f19;font-weight:600}
QPushButton:disabled{color:#87939f}
QCheckBox,QRadioButton{spacing:8px;padding:3px}
QCheckBox::indicator,QRadioButton::indicator{width:17px;height:17px;border:2px solid #9cb0c0;background:#192331;border-radius:3px}
QCheckBox::indicator:checked,QRadioButton::indicator:checked{background:#38ce89;border:2px solid #a5f3ce}
QCheckBox::indicator:hover,QRadioButton::indicator:hover{border-color:#e8edf4}
QCheckBox::indicator:indeterminate{background:#edc464;border-color:#f9e2a5}
QCheckBox::indicator:disabled,QRadioButton::indicator:disabled{background:#27303a;border-color:#56616b}
QCheckBox::indicator:checked:disabled,QRadioButton::indicator:checked:disabled{background:#447d72;border-color:#889ca0}
QRadioButton::indicator{border-radius:9px}
QLabel#head{font-size:23px;font-weight:600}
QLabel#tag{color:#58dfa2;font-weight:600}
QProgressBar{background:#252d39;border:0;max-height:14px}
QProgressBar::chunk{background:#38ce89}
QWidget#strip{background:#1b2531;border:1px solid #344353;border-radius:9px}
QWidget#strip QWidget{background:transparent}
QWidget#strip QPushButton,QWidget#strip QComboBox{background:#263443;padding:5px;border:1px solid #3a4959}
QWidget#strip QPushButton:checked{background:#ecc85f;color:#151a22}
QWidget#strip QPushButton#mute:checked{background:#fe7986}
QLabel#tiny{color:#a4b9cd;font-size:11px;font-weight:600}
QLabel#gain{color:#e1f4fc;font-family:Consolas;font-size:14px}
QLabel#brand{font-weight:700;font-size:19px;color:#57e4bd}
QSlider::groove:vertical{width:6px;background:#0b1018;border:1px solid #384455;border-radius:3px}
QSlider::handle:vertical{height:24px;margin:0 -11px;border-radius:4px;border:1px solid #73899f;background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #ebf2f8,stop:0.45 #a6b8c8,stop:0.5 #112030,stop:0.55 #a6b8c8,stop:1 #698198)}
QSlider::groove:horizontal{height:4px;background:#344051}
QSlider::handle:horizontal{background:#55d9a0;width:13px;margin:-5px 0;border-radius:6px}
"""


def label(t, name=""):
    w = QLabel(t)
    w.setObjectName(name)
    return w


def button(t, f, primary=False):
    w = QPushButton(t)
    w.setObjectName("primary" if primary else "")
    w.clicked.connect(lambda: guard(f))
    return w


def guard(f):
    try:
        return f()
    except Exception as e:
        QMessageBox.warning(None, "Stem Studio", str(e))


def number(x=0, lo=0, hi=100000, d=3):
    w = QDoubleSpinBox()
    w.setDecimals(d)
    w.setRange(lo, hi)
    w.setValue(x)
    w.setKeyboardTracking(False)
    return w


def combo(items):
    w = QComboBox()
    w.addItems(items)
    return w


def box(*items, vertical=False):
    w = QWidget()
    l = (QVBoxLayout if vertical else QHBoxLayout)(w)
    l.setContentsMargins(0, 0, 0, 0)
    for item in items:
        if item is None:
            l.addStretch()
        else:
            l.addWidget(label(item) if isinstance(item, str) else item)
    return w


def col(*items):
    return box(*items, vertical=True)


def scroll(w):
    a = QScrollArea()
    a.setWidgetResizable(True)
    a.setWidget(w)
    return a


def pick(
    save=False,
    filters="Audio (*.wav *.flac *.mp3 *.m4a *.aac *.aiff *.ogg *.opus *.wma *.aif)",
):
    f = QFileDialog.getSaveFileName if save else QFileDialog.getOpenFileName
    return f(None, "Choose a new filename" if save else "Open", str(ROOT), filters)[0]


def export(a):
    p = pick(True, "Audio (*.wav *.flac *.mp3 *.m4a)")
    if p:
        E.export_audio(p, a, SR)


def clock(seconds):
    m, cs = divmod(round(seconds * 100), 6000)
    return f"{m}:{cs/100:05.2f}"


class ResetDial(QDial):
    def paintEvent(self, event):
        from PySide6.QtGui import QPen

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        value = (self.value() - self.minimum()) / (self.maximum() - self.minimum())
        p.setPen(QPen(QColor("#465568"), 2))
        p.drawArc(2, 2, 32, 32, 225 * 16, -270 * 16)
        color = QColor(getattr(self, "accent", "#66dec4"))
        p.setPen(QPen(color, 2))
        start = 0.5 if self.minimum() < 0 else 0
        p.drawArc(
            2,
            2,
            32,
            32,
            round((225 - 270 * start) * 16),
            round((start - value) * 270 * 16),
        )
        p.setBrush(QColor("#303e50"))
        p.setPen(QPen(QColor("#101821"), 2))
        p.drawEllipse(5, 5, 26, 26)
        p.translate(18, 18)
        p.rotate(270 * value - 135)
        p.setPen(QPen(color, 2))
        p.drawLine(0, -11, 0, -4)
        p.end()

    def mouseDoubleClickEvent(self, event):
        self.setValue(0)


class ResetFader(QSlider):
    def mouseDoubleClickEvent(self, event):
        self.setValue(0)


class Meter(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedWidth(58)
        self.levels = (-180, -180)
        self.hold = [-180, -180]
        self.until = [0, 0]
        self.clip = False
        self.setToolTip("Stereo peak • click to clear clip")

    def mousePressEvent(self, e):
        self.clip = False
        self.update()

    def read(self, levels):
        now = time.monotonic()
        self.levels = levels
        for i, v in enumerate(levels):
            if v >= 0:
                self.clip = True
            if v >= self.hold[i] or now > self.until[i]:
                self.hold[i] = v
                self.until[i] = now + 1
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        h = self.height() - 14
        font = p.font()
        font.setPixelSize(10)
        p.setFont(font)
        p.fillRect(2, 0, 25, 5, QColor("#fc5866" if self.clip else "#432735"))
        for db in (0, -6, -12, -24, -36, -48, -60):
            p.setPen(QColor("#96a9b9"))
            p.drawText(31, int(11 - db * h / 60), str(db))
        for i, v in enumerate(self.levels):
            for y in range(0, h, 5):
                db = -60 * y / h
                active = v >= db or abs(db - self.hold[i]) < 150 / h
                color = (
                    ("#ff5b6d" if db >= -2 else "#ffc563" if db >= -10 else "#4ce2b1")
                    if active
                    else "#293744"
                )
                p.fillRect(2 + i * 14, 8 + y, 11, 4, QColor(color))
        p.end()


class Wave(QWidget):
    seek = Signal(float)
    select = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(115)
        self.pos = self.start = self.end = self.offset = 0.0
        self.zoom = 1
        self.length = 1
        self.cache_key = None
        self.data = []
        self.markers = []
        self.down = None

    def load(self, arrays):
        self.cache_key = None
        self.data = []
        self.length = max([len(a) for a in arrays] or [SR]) / SR
        for a in arrays:
            step = max(1, len(a) // 60000)
            self.data.append(
                (
                    np.maximum.reduceat(
                        np.max(abs(a), axis=1), np.arange(0, len(a), step)
                    ),
                    step,
                )
            )
        self.offset = self.start = self.end = self.pos = 0
        self.zoom = 1
        self.update()

    def at(self, e):
        return max(
            0,
            min(
                self.length,
                self.offset + e.position().x() / self.width() * self.length / self.zoom,
            ),
        )

    def mousePressEvent(self, e):
        self.down = self.at(e)

    def mouseMoveEvent(self, e):
        if self.down is not None:
            self.start, self.end = sorted([self.down, self.at(e)])
            self.update()

    def mouseReleaseEvent(self, e):
        if self.down is None:
            return
        a, b = sorted([self.down, self.at(e)])
        self.down = None
        if b - a < self.length / self.zoom * 3 / self.width():
            self.seek.emit(a)
        else:
            self.select.emit(a, b)

    def paintEvent(self, event):
        p = QPainter(self)
        w, h = self.width(), self.height()
        scale = w * self.zoom / self.length

        def x(t):
            return round((t - self.offset) * scale)

        key = (w, h, self.offset, self.zoom, self.length, self.devicePixelRatioF())
        if self.cache_key != key:
            dpr = self.devicePixelRatioF()
            self.cache = QPixmap(round(w * dpr), round(h * dpr))
            self.cache.setDevicePixelRatio(dpr)
            self.background(QPainter(self.cache), w, h, scale)
            self.cache_key = key
        p.drawPixmap(0, 0, self.cache)
        p.fillRect(
            QRectF(x(self.start), 22, x(self.end) - x(self.start), h - 22),
            QColor(95, 174, 255, 65),
        )
        p.setPen(QColor("#daac58"))
        for t in self.markers:
            if 0 <= x(t) <= w:
                p.drawLine(x(t), 21, x(t), h)
        for t, title, color in getattr(self, "cues", []):
            if 0 <= x(t) <= w:
                p.setPen(QColor(color))
                p.drawLine(x(t), 21, x(t), h)
                p.drawText(x(t) + 4, 39, title)
        p.setPen(QColor("#ffffff"))
        p.drawLine(x(self.pos), 20, x(self.pos), h)
        p.end()

    def background(self, p, w, h, scale):
        p.fillRect(self.rect(), QColor("#161e28"))
        scale = w * self.zoom / self.length

        def x(t):
            return round((t - self.offset) * scale)

        step = max(1, w // 100)
        for i in range(step):
            px = i * w // step
            p.setPen(QColor("#30404d"))
            p.drawLine(px, 22, px, h)
            p.setPen(QColor("#99adbf"))
            p.drawText(px + 4, 16, clock(self.offset + px / scale))
        height = (h - 24) / max(1, len(self.data))
        for k, (data, stride) in enumerate(self.data):
            mid = round(23 + (k + 0.5) * height)
            p.setPen(
                QColor(self.colors[k] if getattr(self, "colors", None) else "#46d3b4")
            )
            edges = ((self.offset + np.arange(w + 1) / scale) * SR / stride).astype(int)
            for i, j in enumerate(edges[:-1]):
                if j >= len(data):
                    break
                y = round(
                    min(1, np.max(data[j : max(j + 1, edges[i + 1])])) * height * 0.47
                )
                p.drawLine(i, mid - y, i, mid + y)
        p.end()


class Studio(QMainWindow):
    def __init__(self):
        super().__init__()
        ROOT.mkdir(exist_ok=True)
        QApplication.setStyle("Fusion")
        self.setWindowTitle("Stem Studio | The Gilbert Collective • Preview 5.4")
        self.resize(1360, 830)
        self.setStyleSheet(STYLE)
        self.setWindowIcon(QIcon(str(Path(__file__).with_name("StemStudio.ico"))))
        self.song = None
        self.prefs = QSettings("Gilbert Collective", "Stem Studio")
        self.monitor = LiveMix()
        self.mix = LiveMix()
        self.tracks = []
        self.buses = {k: E.defaults() for k in ("Drums", "Vocals", "Instruments")}
        self.master = dict(E.defaults(), ceiling=-1)
        self.jobs = queue.Queue()
        self.busy = False
        self.cancel = threading.Event()
        self.proc = None
        self.capture = None
        self.meters = []
        self.repeat = False
        self.offset = 0
        self.current = None
        self.db = sqlite3.connect(ROOT / "catalog.sqlite")
        self.db.execute(
            "create table if not exists labels(path text primary key,label text,evidence text)"
        )
        self.nav = QListWidget()
        self.nav.setFixedWidth(177)
        self.nav.setSpacing(2)
        self.stack = QStackedWidget()
        self.status = label("Ready", "tag")
        self.status.setMinimumWidth(360)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.progress = QProgressBar()
        self.progress.hide()
        self.cards = []
        for name, make in [
            ("Audio Downloader", self.downloader),
            ("Dance Editor", self.dance),
            ("Mixer", self.console),
            ("AI Separation", self.separation),
            ("Live Sets", self.sets),
            ("Restoration", self.restore),
            ("Stem Detective", self.detect),
            ("Music Library", self.library),
            ("Vinyl Ripper", self.vinyl),
            ("Mastering Studio", self.mastering),
            ("Settings", self.settings),
        ]:
            self.nav.addItem(name)
            page = make()
            self.cards.append(page)
            if name == "Dance Editor":
                page.layout().setSpacing(6)
            else:
                container = QScrollArea()
                container.setWidgetResizable(True)
                container.setStyleSheet(
                    "QScrollArea{border:0;padding:0;background:#10141b}"
                )
                container.setWidget(page)
                page = container
            self.stack.addWidget(col(label(name, "head"), page))
        self.nav.setIconSize(
            self.style().pixelMetric(QStyle.PM_SmallIconSize) * QSize(1, 1)
        )
        for i, icon in enumerate(
            [
                QStyle.SP_ArrowDown,
                QStyle.SP_MediaPlay,
                QStyle.SP_MediaVolume,
                QStyle.SP_FileDialogDetailedView,
                QStyle.SP_MediaSkipForward,
                QStyle.SP_BrowserReload,
                QStyle.SP_FileDialogContentsView,
                QStyle.SP_DirIcon,
                QStyle.SP_DriveCDIcon,
                QStyle.SP_MediaVolume,
                QStyle.SP_ComputerIcon,
            ]
        ):
            self.nav.item(i).setIcon(self.style().standardIcon(icon))
        self.nav.currentRowChanged.connect(self.switch)
        self.nav.setCurrentRow(0)
        rail = col(
            label("  STEM STUDIO", "brand"),
            label("   GILBERT COLLECTIVE", "tiny"),
            self.nav,
            button("Check for updates", self.update_check),
            button("Classic workspace", self.classic),
        )
        main = col(
            self.stack,
            self.progress,
            box(
                self.status,
                None,
                "Output",
                self.devices,
                button("Stop audio", self.stop),
            ),
        )
        rail.setFixedWidth(183)
        root = box(rail, main)
        root.layout().setContentsMargins(12, 14, 12, 12)
        root.layout().setSpacing(18)
        self.setCentralWidget(root)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(45)

    def downloader(self):
        return DownloaderPage(self,ROOT)

    def go(self,name):
        items=self.nav.findItems(name,Qt.MatchExactly)
        if items:self.nav.setCurrentItem(items[0])

    def load_download_song(self,path):
        return Song(path)

    def mastering(self):
        self.mastering_page = MasteringPage(self,Wave)
        return self.mastering_page

    def classic(self):
        self.stop()
        subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("app.py")), "--classic"]
        )

    def switch(self, i):
        self.stop()
        self.stack.setCurrentIndex(i)
        if self.nav.item(i) and self.nav.item(i).text()=="Music Library":
            self.search()

    def stop(self):
        if hasattr(self,'mastering_page'):self.mastering_page.stop_playback()
        self.repeat = False
        self.monitor.stop()
        self.mix.stop()
        self.current = None

    def job(self, title, fn, done):
        if self.busy:
            raise ValueError("Wait for the active job")
        self.started = time.monotonic()
        self.busy = True
        self.cards[1].setEnabled(False)
        self.progress.show()
        self.progress.setRange(0, 0)
        self.status.setText(title)

        def run():
            try:
                self.jobs.put((done, fn()))
            except Exception as ex:
                self.jobs.put((None, str(ex)))

        threading.Thread(target=run, daemon=True).start()

    def tick(self):
        while not self.jobs.empty():
            task, value = self.jobs.get()
            if task == "master_progress":
                self.status.setText(value)
                continue
            if task == "hardware":
                self.hardware.setText(value or "CPU • CUDA unavailable")
                continue
            if task == "log":
                self.log.appendPlainText(value.strip())
                continue
            if task == "progress":
                i, n, p, title = value
                self.progress.setRange(0, 100)
                self.progress.setValue(int((100 * i + p) / n))
                self.status.setText(
                    f"{i + 1}/{n}  {title[:30]}   •   {p:.0f}% of recording   •   {time.monotonic() - self.started:.0f}s"
                )
                continue
            self.busy = False
            self.cards[1].setEnabled(True)
            self.progress.hide()
            self.status.setText("Ready")
            if task is None:
                QMessageBox.warning(self, "Job failed", value)
            else:
                guard(lambda: task(value))
        if hasattr(self,'mastering_page'):self.mastering_page.tick()
        if self.current:
            m, w = self.current
            if m.error:
                self.status.setText(m.error[:90])
                m.error = ""
            if w and m.playing:
                w.pos = max(0, m.pos / SR + self.offset)
                if m.playing and not w.offset <= w.pos < w.offset + w.length / w.zoom:
                    w.offset = max(0, min(w.pos, w.length - w.length / w.zoom))
                w.update()
            if w is self.wave and self.nav.currentItem().text() == "Dance Editor":
                self.time.setText(clock(max(0, m.pos / SR + self.offset)))
        if self.mix.playing:
            self.mixclock.setText(clock(self.mix.pos / SR))
        for key, meter in self.meters:
            if meter.isVisible():
                meter.read(
                    self.mix.stereo.get(key, (-180, -180))
                    if self.mix.playing
                    else (-180, -180)
                )
        if self.capture:
            self.level.setText(f"Input {self.rec.peak:.1f} dBFS  {self.rec.warning}")
            if self.rec.failed or not self.capture.active:
                self.finish_side()

    def listen(self, a, w=None, offset=0, loop=False, lead=0):
        self.stop()
        m = self.monitor
        self.offset = offset - lead / SR
        m.configure([dict(audio=a)], {}, {})
        self.current = (m, w)
        m.loop_start = lead if loop else None
        m.play()

    def closeEvent(self, e):
        if self.busy or self.capture:
            self.status.setText("Stop capture or finish the running job before closing")
            e.ignore()
            return
        self.stop()
        self.closing = True
        self.dock.hide()
        self.mastering_page.clean()
        self.db.close()
        e.accept()

    def dance(self):
        self.wave = Wave()
        self.limit = number(0, 0, 86400, 2)
        self.remaining = label("", "tag")
        self.limit.valueChanged.connect(self.track_limit)
        self.desired = number(120, 10, 800, 2)
        self.duration_name = QCheckBox("Duration in name")
        self.duration_name.setChecked(self.prefs.value("duration", True, type=bool))
        self.bpm_name = QCheckBox("BPM in name")
        self.bpm_name.setChecked(self.prefs.value("bpm", False, type=bool))
        for control, key in [(self.duration_name, "duration"), (self.bpm_name, "bpm")]:
            control.toggled.connect(lambda v, k=key: self.prefs.setValue(k, v))
        self.wave.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.wave.seek.connect(lambda x: guard(lambda: self.seek(x)))
        self.wave.select.connect(self.select_wave)
        self.stats = label(
            "Open a song to begin   •   Drag to select, click to seek", "tag"
        )
        self.time = label("0:00.00")
        self.left = number()
        self.right = number()
        self.stats.setWordWrap(True)
        self.snap = combo(["Free", "Beat", "Measure (4)", "Eight-count"])
        for spin in [self.left, self.right]:
            spin.setFixedWidth(110)
        self.left.valueChanged.connect(self.highlight)
        self.right.valueChanged.connect(self.highlight)
        self.ab = combo(["Edited", "Original"])
        self.ab.setMinimumWidth(110)
        self.ab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.ab.setMaximumWidth(134)
        self.ab.currentIndexChanged.connect(self.toggle)
        self.loop = QCheckBox("Loop selection")
        self.count = QCheckBox("5 6 7 8")
        self.click = QCheckBox("Click")
        self.speed = number(100, 50, 200, 2)
        self.target = number()
        self.bpm = number(120, 20, 400, 2)
        self.pitch = number(0, -12, 12, 1)
        self.fadein = number(0, 0, 600)
        self.fadeout = number(0, 0, 600)
        self.cross = QCheckBox("Overlap crossfade")
        self.norm = QCheckBox("Peak −1 dBFS")
        self.splice = number(8, 0, 1000, 0)
        self.history = QListWidget()
        self.history.itemDoubleClicked.connect(
            lambda _: guard(
                lambda: self.history_move(self.history.currentRow() - self.song.cursor)
            )
        )
        self.scrollbar = QSlider(Qt.Horizontal)
        self.scrollbar.setRange(0, 1000)
        self.scrollbar.valueChanged.connect(lambda x: self.pan(self.wave, x))
        self.extra = scroll(
            col(
                box(
                    "Pending %",
                    self.speed,
                    *[
                        button(str(v), lambda v=v: self.speed.setValue(v))
                        for v in [50, 75, 90, 100, 110, 125]
                    ],
                    button("Apply", self.tempo, True),
                    button("Reset 100%", lambda: self.tempo(100)),
                ),
                box(
                    "Target seconds",
                    self.target,
                    button("Calculate", self.calculate),
                    button("Audition pending", self.sample_rate),
                    "Splice ms",
                    self.splice,
                    self.cross,
                    None,
                ),
                box(
                    "Native BPM",
                    self.bpm,
                    button(
                        "Set BPM",
                        lambda: self.update_song("Correct BPM", bpm=self.bpm.value()),
                    ),
                    button("Count one here", self.anchor),
                    button("Add marker", self.mark),
                    self.click,
                    self.count,
                    None,
                ),
                box(
                    "Fade in • s",
                    self.fadein,
                    "Fade out • s",
                    self.fadeout,
                    self.norm,
                    button("Apply sound", self.finish),
                    None,
                ),
                box(
                    button("Suggest splice", self.suggest),
                    button("Save project", self.save),
                    button("Reopen", self.reopen),
                    button("Dance Player", self.player),
                    None,
                ),
                box(
                    "Pitch • semitones",
                    self.pitch,
                    button(
                        "Apply pitch",
                        lambda: self.update_song("Pitch", pitch=self.pitch.value()),
                    ),
                    button("Restore cut", self.restore_cut),
                    button("Edit stems together", self.stem_edits),
                    None,
                ),
                box(
                    "Desired BPM",
                    self.desired,
                    button("Set tempo", self.set_tempo_bpm),
                    button("Measure edited BPM", self.measure),
                    None,
                ),
                box(
                    "Limit • seconds",
                    self.limit,
                    self.remaining,
                    None,
                    self.duration_name,
                    self.bpm_name,
                ),
                box(
                    "Select counts",
                    *[button(str(n), lambda n=n: self.counts(n)) for n in (8, 16, 32)],
                    button("Recover autosave", self.recover),
                    None,
                ),
                self.history,
            )
        )
        self.extra.setMinimumHeight(100)
        self.extra.setMaximumHeight(285)
        self.extra.hide()
        adv = button(
            "Inspector", lambda: self.extra.setVisible(not self.extra.isVisible())
        )
        return col(
            box(
                button("Open song", self.open_song, True),
                button("Analyze beats", self.analyze),
                self.ab,
                None,
                button("Undo", lambda: self.history_move(-1)),
                button("Redo", lambda: self.history_move(1)),
                adv,
                button("Export", self.export_edit, True),
            ),
            self.stats,
            self.wave,
            box(
                self.scrollbar,
                button("−", lambda: self.zoom(self.wave, 0.5)),
                button("+", lambda: self.zoom(self.wave, 2)),
                button("Fit", self.fit),
                button("Fit selection", lambda: self.fit(True)),
            ),
            box(
                button("−10 s", lambda: self.seek(self.wave.pos - 10)),
                button("Play / pause", self.play, True),
                button("Stop", self.reset),
                button("+10 s", lambda: self.seek(self.wave.pos + 10)),
                self.time,
                self.loop,
                None,
            ),
            box(
                "In",
                self.left,
                "Out",
                self.right,
                self.snap,
                button("Preview splice", lambda: self.cut(False, True)),
                button("Remove middle", lambda: self.cut(False), True),
                button("Keep", lambda: self.cut(True)),
            ),
            self.extra,
        )

    def sync_scroll(self):
        w = self.wave
        self.scrollbar.blockSignals(True)
        self.scrollbar.setValue(
            round(1000 * w.offset / max(0.001, w.length - w.length / w.zoom))
        )
        self.scrollbar.blockSignals(False)
        w.update()

    def fit(self, selection=False):
        w = self.wave
        self.require()
        a, b = self.left.value(), self.right.value()
        if selection and b <= a:
            raise ValueError("Select a passage first")
        w.zoom = w.length / (b - a) if selection else 1
        w.offset = a if selection else 0
        self.sync_scroll()

    def counts(self, n):
        song = self.require()
        if self.ab.currentIndex():
            raise ValueError("Switch to Edited")
        grid = song.grid()
        i = int(np.argmin(abs(grid - self.wave.pos)))
        if i + n >= len(grid):
            raise ValueError("Move earlier in the song")
        self.snap.setCurrentText("Beat")
        self.select(grid[i], grid[i + n])

    def track_limit(self):
        d = self.limit.value() - (self.song.duration if self.song else 0)
        self.remaining.setText(
            ("Over by " if d < 0 else "Under by ") + clock(abs(d))
            if self.limit.value()
            else "Off"
        )
        self.remaining.setStyleSheet(
            "color:#ff947e" if d < 0 and self.limit.value() else ""
        )

    def restore_cut(self):
        song = self.require()
        choices = {
            f"{i+1} • {v['title']}": i
            for i, v in enumerate(song.history[: song.cursor + 1])
            if i and len(v["cuts"]) > len(song.history[i - 1]["cuts"])
        }
        if not choices:
            raise ValueError("No cut in the current edit history")
        choice, ok = QInputDialog.getItem(
            self,
            "Restore a cut",
            "Rewind to just before this edit • Redo remains available",
            list(choices),
            0,
            False,
        )
        if ok:
            self.history_move(choices[choice] - 1 - song.cursor)

    def stem_edits(self):
        song = self.require()
        paths = QFileDialog.getOpenFileNames(
            self,
            "Choose aligned stems matching the original length",
            str(ROOT),
            "WAV (*.wav)",
        )[0]
        if not paths:
            return
        folder = ROOT / "Edited stems" / str(time.time_ns())

        def work():
            folder.mkdir(parents=True)
            output = []
            for i, p in enumerate(paths):
                stem = Song(p)
                if len(stem.original) != len(song.original):
                    raise ValueError("Stems must align exactly with the original")
                audio = stem.render(dict(song.state, normalize=False))[1]
                audio = np.pad(
                    audio[: len(song.audio)],
                    ((0, max(0, len(song.audio) - len(audio))), (0, 0)),
                )
                target = folder / (str(i + 1) + " - " + Path(p).stem + ".wav")
                E.export_audio(target, audio, SR)
                output.append(target)
            return output

        self.job(
            "Rendering aligned edits…", work, lambda paths: self.import_paths(paths)
        )

    def set_tempo_bpm(self):
        b = self.require().state["bpm"]
        if not b:
            raise ValueError("Analyze beats or enter native BPM first")
        target = self.desired.value() / b
        if not 0.5 <= target <= 2:
            raise ValueError("Tempo must stay between 50 and 200%")
        self.tempo(target * 100)

    def measure(self):
        song = self.require()
        if self.ab.currentIndex():
            raise ValueError("Switch to Edited")

        def done(result):
            bpm, beats = result
            if not bpm or len(beats) < 3:
                raise ValueError("Insufficient beats")
            title = f"{bpm:.1f} measured"
            if len(beats) > 12:
                lo, hi = np.percentile(480 / (beats[8:] - beats[:-8]), [10, 90])
                if hi - lo > 4:
                    title += f" ({lo:.0f}–{hi:.0f})"
            self.update_song("Measure edited BPM", measured=title, measured_bpm=bpm)

        self.job("Measuring edited tempo…", lambda: E.beatmap(song.audio, SR), done)

    def autosave(self):
        path = ROOT / "Autosave"
        try:
            path.mkdir(exist_ok=True)
            temp = path / f"{time.time_ns()}.tmp"
            self.song.save(
                temp,
                dict(
                    selection=[self.left.value(), self.right.value()],
                    snap=self.snap.currentText(),
                ),
            )
            temp.replace(path / (self.song.identity + ".dance"))
        except OSError as e:
            self.status.setText(f"Autosave failed • {e}")

    def recover(self):
        p = QFileDialog.getOpenFileName(
            self, "Recover editing session", str(ROOT / "Autosave"), "Dance (*.dance)"
        )[0]
        if p:
            self.job("Restoring…", lambda: Song.load(p), self.loaded)

    def export_path(self, name, duration, bpm):
        folder = Path(self.prefs.value("folder", str(ROOT)))
        if not folder.is_dir():
            folder = ROOT
        minutes, seconds = divmod(round(duration), 60)
        if self.duration_name.isChecked():
            name += f" - {minutes}m{seconds:02d}s"
        if bpm and self.bpm_name.isChecked():
            name += f" - {round(bpm,1):g}BPM"
        ext = self.prefs.value("ext", ".wav")
        path = folder / (name + ext)
        i = 2
        while path.exists():
            path = folder / f"{name} v{i}{ext}"
            i += 1
        p, fmt = QFileDialog.getSaveFileName(
            self,
            "Export audio",
            str(path),
            "WAV (*.wav);;MP3 (*.mp3);;FLAC (*.flac);;M4A (*.m4a)",
            {
                ".wav": "WAV (*.wav)",
                ".mp3": "MP3 (*.mp3)",
                ".flac": "FLAC (*.flac)",
                ".m4a": "M4A (*.m4a)",
            }.get(ext, "WAV (*.wav)"),
        )
        if not p:
            return
        p = Path(p)
        if not p.suffix:
            p = p.with_suffix("." + fmt.split(".")[1].strip(")"))
        if p.exists():
            raise FileExistsError("Choose a new name to protect existing files")
        self.prefs.setValue("folder", str(p.parent))
        self.prefs.setValue("ext", p.suffix.lower())
        return p

    def export_edit(self):
        song = self.require()
        state = song.state
        bpm = (
            state["measured_bpm"]
            if state.get("measured")
            else state["bpm"] * state["rate"]
        )
        path = self.export_path(song.path.stem, song.duration, bpm)
        if path:
            self.job(
                "Exporting…",
                lambda: E.export_audio(path, song.audio, SR),
                lambda _: self.status.setText("Saved " + path.name),
            )

    def require(self):
        if not self.song:
            raise ValueError("Open a song first")
        return self.song

    def open_song(self):
        p = pick()
        if p:
            self.job("Decoding…", lambda: Song(p), self.loaded)

    def loaded(self, s):
        self.stop()
        self.go("Dance Editor")
        self.song = s
        self.wave.zoom = 1
        self.wave.offset = 0
        self.time.setText(clock(0))
        self.ab.setCurrentIndex(0)
        self.refresh()
        self.select(*s.state.get("selection", [0, 0]))
        for name in ["loop", "count", "click"]:
            getattr(self, name).setChecked(s.state.get(name, False))

    def refresh(self):
        song = self.require()
        s = song.state
        r = s["rate"]
        b = s["bpm"]
        d = len(song.original) / SR
        self.wave.load([song.audio])
        self.scrollbar.setValue(0)
        self.wave.cues = [(x / r, n, c) for x, n, c in s.get("cues", [])]
        self.track_limit()
        if b:
            self.desired.setValue(b * r)
            self.mixbpm.setValue(b * r)
        self.wave.markers = [x / r for x in s["markers"]]
        original_bpm = (
            f"{song.estimate:.1f} est."
            if song.estimate
            else (f"{b:.1f} set" if b else "—")
        )
        target_bpm = f"{b * r:.1f}" if b else "—"
        if b:
            grid = song.grid()
            if len(grid):
                first = int(np.argmin(abs(grid - s["one"] / r))) % 4
                self.wave.markers += list(grid[first::4])
        removed = d - len(song.base) / SR
        current = s.get("measured") or (target_bpm + " calculated" if b else "—")
        self.stats.setText(
            f"Original  {clock(d)}     •     Edited  {clock(song.duration)}     •     Cut  {clock(removed)}     •     Tempo  {r:.1%}     •     BPM  {original_bpm} → {current}"
        )
        self.status.setText(song.path.name[:65])
        self.select(0, 0)
        self.time.setText(clock(0))
        self.speed.setValue(r * 100)
        self.target.setValue(song.duration)
        self.bpm.setValue(b or 120)
        self.pitch.setValue(s.get("pitch", 0))
        self.fadein.setValue(s["fade_in"])
        self.fadeout.setValue(s["fade_out"])
        self.norm.setChecked(s["normalize"])
        self.splice.setValue(s["splice"])
        self.snap.setCurrentText(s["snap"])
        self.history.clear()
        self.history.addItems([x["title"] for x in song.history])
        self.history.setCurrentRow(song.cursor)

    def toggle(self):
        self.stop()
        if self.song:
            if self.ab.currentIndex():
                self.wave.load([self.song.original])
                self.wave.markers = []
                self.wave.cues = []
                self.select(0, 0)
            else:
                self.refresh()

    def reset(self):
        self.stop()
        self.wave.pos = 0
        self.time.setText(clock(0))
        self.wave.update()

    def seek(self, x):
        self.require()
        playing = self.monitor.playing
        self.stop()
        self.wave.pos = max(0, min(self.wave.length, x))
        self.time.setText(clock(self.wave.pos))
        self.wave.update()
        if playing:
            self.play()

    def select(self, x, y):
        self.left.setValue(x)
        self.right.setValue(y)

    def select_wave(self, x, y):
        # Keep pointer dragging responsive; snap final handles on mouse-up so
        # the highlighted range is the same one Preview and Cut will use.
        if self.song and not self.ab.currentIndex():
            mode = self.snap.currentText()
            if mode != "Free":
                try:
                    x, y = self.song.snap(x, min(y, self.song.duration), mode)
                except (ValueError, IndexError):
                    # No analyzed/manual grid, or no full interval remains.
                    # Preserve the user's raw selection; Cut keeps its validation.
                    pass
        self.select(x, y)
        # A repeated selection can leave both spin values unchanged; the raw
        # during-drag highlight still needs a final repaint from those values.
        self.highlight()

    def highlight(self):
        self.wave.start = self.left.value()
        self.wave.end = self.right.value()
        self.wave.update()

    def zoom(self, w, k):
        w.zoom = max(0.01 if w is self.wave else 1, min(4096, w.zoom * k))
        w.offset = max(
            0, min(w.pos - w.length / w.zoom / 2, w.length - w.length / w.zoom)
        )
        if w is self.wave:
            self.sync_scroll()
        w.update()

    def pan(self, w, x):
        w.offset = x / 1000 * max(0, w.length * (1 - 1 / w.zoom))
        w.update()

    def play(self):
        s = self.require()
        if self.current and self.current[1] is self.wave and self.monitor.playing:
            self.monitor.pause()
            self.wave.pos = max(0, self.monitor.pos / SR + self.offset)
            return
        orig = self.ab.currentIndex()
        a = s.original if orig else s.audio
        loop = self.loop.isChecked()
        x, y = (
            (self.left.value(), self.right.value())
            if loop
            else (
                self.wave.pos if self.wave.pos < self.wave.length else 0,
                self.wave.length,
            )
        )
        if y <= x:
            raise ValueError("Select a loop region")
        rate = 1 if orig else s.state["rate"]
        bpm = s.state["bpm"] * rate
        a, lead = rehearsal(
            E.trim(a, SR, x, min(y, self.wave.length)),
            bpm,
            self.count.isChecked(),
            self.click.isChecked(),
            (s.state["one"] / rate - x) % (60 / bpm) if bpm else 0,
        )
        self.listen(a, self.wave, x, loop, lead)
        self.status.setText(("Original" if orig else "Edited") + "   •   Playing")

    def change(self, f):
        self.require()
        if self.ab.currentIndex():
            raise ValueError("Switch to Edited before editing")
        self.stop()
        old = self.song.state
        span, offset = self.wave.length / self.wave.zoom, self.wave.offset
        pos = self.wave.pos
        x, y = self.left.value(), self.right.value()

        def done(_):
            self.refresh()
            self.wave.zoom = self.wave.length / span
            self.wave.offset = min(offset, max(0, self.wave.length - 0.001))
            self.sync_scroll()
            if self.song.state["cuts"] == old["cuts"]:
                scale = old["rate"] / self.song.state["rate"]
                self.select(x * scale, y * scale)
                self.seek(pos * scale)
            else:
                keep = (
                    len(self.song.state["cuts"]) > len(old["cuts"])
                    and self.song.state["cuts"][-1][0]
                )
                if keep:
                    self.wave.offset = 0
                    self.sync_scroll()
                cut = (
                    self.song.state["cuts"]
                    if len(self.song.state["cuts"]) > len(old["cuts"])
                    else old["cuts"]
                )[-1]
                self.seek(
                    0
                    if keep
                    else min(cut[1] / SR / self.song.state["rate"], self.song.duration)
                )

            self.autosave()

        self.job("Rendering…", f, done)

    def update_song(self, title, **kw):
        kw.setdefault("snap", self.snap.currentText())
        kw.setdefault("splice", self.splice.value())
        if any(k in kw for k in ("rate", "bpm", "cuts")):
            kw["measured"] = None
        self.change(lambda: self.song.edit(title, **kw))

    def history_move(self, k):
        self.change(lambda: self.song.move(self.song.cursor + k))

    def tempo(self, v=None):
        v = v or self.speed.value()
        self.update_song(f"Tempo {v:.2f}%", rate=v / 100)

    def calculate(self):
        self.speed.setValue(100 * self.require().target(self.target.value()))

    def sample_rate(self):
        s = self.require()
        r = self.speed.value() / 100
        self.job(
            "Rendering audition…",
            lambda: s.render(dict(s.state, rate=r))[1],
            lambda a: self.listen(a[: SR * 15]),
        )

    def finish(self):
        self.update_song(
            "Fades and level",
            fade_in=self.fadein.value(),
            fade_out=self.fadeout.value(),
            normalize=self.norm.isChecked(),
        )

    def anchor(self):
        self.update_song(
            "Count one",
            one=self.wave.pos * self.require().state["rate"],
            bpm=self.bpm.value(),
        )

    def mark(self):
        s = self.require().state
        name, ok = QInputDialog.getText(self, "Choreography", "Marker name")
        if not ok or not name.strip():
            return
        color = QColorDialog.getColor(QColor("#ffba66"), self)
        if color.isValid():
            self.update_song(
                "Marker • " + name,
                cues=s.get("cues", [])
                + [[self.wave.pos * s["rate"], name.strip(), color.name()]],
            )

    def analyze(self):
        song = self.require()

        def setbeats(result):
            bpm, beats = result
            if not bpm or not len(beats):
                raise ValueError("No beats found. Set BPM manually.")
            song.estimate = bpm
            song.beats = list(beats)
            self.update_song("Analyze beats", bpm=bpm, one=float(beats[0]))

        if self.ab.currentIndex():
            raise ValueError("Switch to Edited first")
        self.stop()
        self.job("Analyzing…", lambda: E.beatmap(song.original, SR), setbeats)

    def suggest(self):
        s = self.require()
        opts = {}
        for mode in ["Eight-count", "Measure (4)", "Beat"]:
            try:
                a, b = s.snap(self.left.value(), self.right.value(), mode)
                opts[f"{mode}    {clock(a)} — {clock(b)}"] = (mode, a, b)
            except (ValueError, IndexError):
                pass
        if not opts:
            raise ValueError("Analyze beats and select a longer passage")
        key, ok = QInputDialog.getItem(
            self, "Splice suggestions", "Choose to audition only", list(opts), 0, False
        )
        if ok:
            mode, a, b = opts[key]
            self.snap.setCurrentText(mode)
            self.select(a, b)
            self.cut(False, True)

    def cut(self, keep, preview=False):
        s = self.require()
        if self.ab.currentIndex():
            raise ValueError("Switch to Edited")
        mode = self.snap.currentText()
        x, y = s.snap(self.left.value(), min(self.right.value(), s.duration), mode)
        ms = self.splice.value()
        changes = dict(cuts=s.decision(x, y, keep, ms), splice=ms, snap=mode)
        if not keep and self.cross.isChecked():
            decision = changes["cuts"][-1]
            overlap = min(
                round(decision[3] * SR / 1000), decision[1], len(s.base) - decision[2]
            )
            decision.append(overlap)
            x = max(0, x - overlap / (SR * s.state["rate"]))
        if preview:
            self.job(
                "Auditioning splice…",
                lambda: s.render(dict(s.state, **changes))[1],
                lambda a: self.listen(
                    a[max(0, round((x - 3) * SR)) : round((x + 3) * SR)]
                ),
            )
            return
        one = s.state["one"] / s.state["rate"]
        if keep:
            one = max(0, one - x)
        elif one >= y:
            one -= y - x
        elif one >= x:
            one = x
        changes["one"] = one * s.state["rate"]
        r = s.state["rate"]
        changes["cues"] = [
            [(t - x if keep else t if t < x else t - y + x) * r, name, color]
            for m, name, color in s.state.get("cues", [])
            for t in [m / r]
            if (x <= t < y) == keep
        ]
        changes["markers"] = [
            (t - x if keep else t if t < x else t - y + x) * s.state["rate"]
            for t in [m / s.state["rate"] for m in s.state["markers"]]
            if (x <= t < y) == keep
        ]
        self.update_song(
            ("Keep" if keep else "Cut") + f" {clock(x)} — {clock(y)}", **changes
        )

    def save(self):
        p = pick(True, "Dance (*.dance)")
        if p:
            self.require().save(
                p,
                dict(
                    snap=self.snap.currentText(),
                    splice=self.splice.value(),
                    selection=[self.left.value(), self.right.value()],
                    loop=self.loop.isChecked(),
                    count=self.count.isChecked(),
                    click=self.click.isChecked(),
                ),
            )

    def reopen(self):
        p = pick(False, "Dance (*.dance)")
        if p:
            try:
                s = Song.load(p)
            except FileNotFoundError:
                alt = pick()
                if not alt:
                    return
                s = Song.load(p, alt)
            self.loaded(s)

    def player(self):
        song = self.require()
        path = pick(True, "Offline player (*.html)")
        if path:
            self.job(
                "Embedding offline track…",
                lambda: A.player(path, song.path.stem, song.audio),
                lambda _: self.status.setText("Saved single-song player"),
            )

    def console(self):
        self.timeline = Wave()
        self.timeline.setMinimumHeight(96)
        self.timeline.setMaximumHeight(145)
        self.timeline.seek.connect(self.mixer_seek)
        self.channels = QHBoxLayout()
        self.channels.setAlignment(Qt.AlignLeft)
        self.channels.setSpacing(7)
        surface = QWidget()
        surface.setLayout(self.channels)
        self.devices = combo(["System default"])
        try:
            import sounddevice as sd

            for i, d in enumerate(sd.query_devices()):
                if d["max_output_channels"] >= 2:
                    host = sd.query_hostapis(d["hostapi"])["name"]
                    self.devices.addItem(d["name"] + " • " + host, i)
        except Exception:
            pass
        self.devices.setMaximumWidth(300)
        self.devices.setCurrentText(self.prefs.value("output", "System default"))
        self.devices.currentIndexChanged.connect(self.output)
        self.output()
        bar = QSlider(Qt.Horizontal)
        bar.setRange(0, 1000)
        bar.valueChanged.connect(lambda x: self.pan(self.timeline, x))
        self.mixclock = label("0:00.00", "tag")
        self.mixbpm = number(120, 20, 400, 1)
        self.mixbpm.valueChanged.connect(self.sync)
        self.groups = QCheckBox("Groups")
        self.groups.toggled.connect(self.rebuild)
        self.rebuild()
        self.dock = QDockWidget("Studio Mixer", self)
        self.dock.setFeatures(
            QDockWidget.DockWidgetFloatable
            | QDockWidget.DockWidgetMovable
            | QDockWidget.DockWidgetClosable
        )
        self.dock.setWidget(scroll(surface))
        self.dock.setMinimumHeight(340)
        self.dock.visibilityChanged.connect(self.redock)
        self.dock.setAllowedAreas(Qt.NoDockWidgetArea)
        self.dock.setTitleBarWidget(QWidget())
        self.dockslot = col(self.dock)
        return col(
            box(
                button("Add tracks", self.import_tracks, True),
                button("Open", self.session_load),
                button("Save", self.session_save),
                button("Presets", self.presets),
                None,
                button("Aligned WAV", self.aligned),
                button("To Dance", lambda: self.mixdown(True)),
                button("Export mix", self.mixdown, True),
            ),
            self.timeline,
            bar,
            box(
                button("Play / pause", self.monitor_mix, True),
                button("Stop", self.stop),
                self.mixclock,
                button("−", lambda: self.zoom(self.timeline, 0.5)),
                button("+", lambda: self.zoom(self.timeline, 2)),
                None,
                "BPM",
                self.mixbpm,
                self.groups,
                button("Float / dock", self.float_mixer),
            ),
            self.dockslot,
        )

    def float_mixer(self):
        if self.dock.isFloating() and self.dock.isWindow():
            self.attach_mixer()
        else:
            self.dock.setTitleBarWidget(None)
            self.dock.setFloating(True)
            self.dock.resize(1100, 560)
            self.dock.show()

    def redock(self, visible):
        if (
            not visible
            and self.dock.isWindow()
            and self.isVisible()
            and not getattr(self, "closing", False)
        ):
            QTimer.singleShot(0, self.attach_mixer)

    def attach_mixer(self):
        self.dock.setParent(self.dockslot, Qt.Widget)
        self.dock.setTitleBarWidget(QWidget())
        self.dockslot.layout().addWidget(self.dock)
        self.dock.show()

    def output(self):
        self.stop()
        self.mix.device = self.monitor.device = self.devices.currentData()
        if self.sender() is self.devices:
            self.prefs.setValue("output", self.devices.currentText())

    def mixer_seek(self, x):
        self.mixclock.setText(clock(x))
        self.mix.seek(x)
        self.timeline.pos = x
        self.timeline.update()

    def monitor_mix(self):
        if not self.tracks:
            raise ValueError("Add audio first")
        if self.mix.playing:
            self.mix.pause()
        else:
            self.current = (self.mix, self.timeline)
            self.offset = 0
            self.mix.play()

    def import_tracks(self):
        paths = QFileDialog.getOpenFileNames(self, "Select tracks")[0]
        if paths:
            self.import_paths(paths)

    def import_paths(self, paths, names=None):
        def load():
            rows = []
            for i, p in enumerate(paths):
                name = names[i] if names else Path(p).stem
                rows.append(
                    dict(
                        E.defaults(),
                        audio=E.decode(p)[0],
                        name=name,
                        path=str(p),
                        bus=E.guess_bus(name),
                    )
                )
            return rows

        def done(rows):
            self.tracks.extend(rows)
            self.go("Mixer")
            self.rebuild()

        self.job("Loading tracks…", load, done)

    def sync(self):
        self.master["bpm"] = self.mixbpm.value()
        self.mix.configure(self.tracks, self.buses, self.master)

    def rebuild(self):
        self.stop()
        for name, settings in bus.returns().items():
            self.buses.setdefault(name, settings)
        self.tracks.sort(key=lambda t: bus.instrument(t["name"]))
        self.sync()
        self.timeline.colors = [
            bus.COLORS[bus.instrument(t["name"])] for t in self.tracks
        ]
        self.timeline.load([t["audio"] for t in self.tracks])
        self.meters = []
        while self.channels.count():
            self.channels.takeAt(0).widget().deleteLater()
        for i, t in enumerate(self.tracks):
            self.strip(t["name"], t, i)
        for key, t in self.buses.items():
            if "effect" in t or self.groups.isChecked():
                self.strip(key, t, key)
        self.strip("Master", self.master, "Master")

    def strip(self, name, t, key):
        track = isinstance(key, int)
        fx = "effect" in t
        color = (
            bus.COLORS[bus.instrument(name)]
            if track
            else {"FX 1": "#ff96bd", "FX 2": "#ecd273", "Master": "#f3f7ff"}.get(
                name, "#91a5be"
            )
        )

        def change(k, value):
            t[k] = value
            self.sync()

        def toggle(k, caption):
            b = QPushButton(caption)
            b.setCheckable(True)
            b.setChecked(bool(t.get(k)))
            b.setObjectName("mute" if k == "mute" else "solo")
            b.toggled.connect(lambda v: change(k, v))
            return b

        def dial(k, caption):
            d = ResetDial()
            d.accent = {"FX 1": "#ff96bd", "FX 2": "#ecd273"}.get(k, color)
            d.setRange(-100 if k == "pan" else 0, 100)
            d.setFixedSize(36, 36)
            d.setValue(round(t.get(k, 0) * (100 if k == "pan" else 1)))
            d.setToolTip(caption + " • double-click to reset")
            title = label("", "tiny")
            title.setAlignment(Qt.AlignCenter)

            def display(v):
                title.setText(
                    ("C" if v == 0 else f"{abs(v)}{'L' if v<0 else 'R'}")
                    if k == "pan"
                    else f"{caption} {v}"
                )

            display(d.value())
            d.valueChanged.connect(
                lambda v: (display(v), change(k, v / 100 if k == "pan" else v))
            )
            return col(box(None, d, None), title)

        title = label(
            ({"FX 1": "A • FX 1", "FX 2": "B • FX 2"}.get(name, name.split(" - ")[-1]))[
                :14
            ].upper()
        )
        title.setTextFormat(Qt.PlainText)
        title.setToolTip(name)
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(
            f"border-top:3px solid {color};color:{color};padding:6px 0;font-weight:bold"
        )
        meter = Meter()
        self.meters.append((key, meter))
        f = ResetFader(Qt.Vertical)
        f.setRange(-600, 120)
        f.setValue(round(t["db"] * 10))
        f.setMinimumHeight(128)
        f.setFixedWidth(34)
        db = label(f"{t['db']:+.1f} dB", "gain")
        db.setAlignment(Qt.AlignCenter)
        f.valueChanged.connect(
            lambda v: (change("db", v / 10), db.setText(f"{v/10:+.1f} dB"))
        )

        def remove():
            self.tracks = [x for x in self.tracks if x is not t]
            self.rebuild()

        if track:
            dest = combo(
                ["Direct"] + [k for k, v in self.buses.items() if "effect" not in v]
            )
            dest.setCurrentText(t["bus"])
            dest.currentTextChanged.connect(lambda v: change("bus", v))
            top = box(dial("FX 1", "A"), dial("FX 2", "B"))
            bottom = box(button("FX", lambda: self.effects(t)), button("×", remove))
        else:
            dest = label("Stereo out" if key == "Master" else "To master", "tiny")
            dest.setAlignment(Qt.AlignCenter)
            top = label("−1 dBFS" if key == "Master" else "Group", "tiny")
            top.setAlignment(Qt.AlignCenter)
            if fx:
                top = combo(bus.EFFECTS)
                top.setCurrentText(t["effect"])
                top.currentTextChanged.connect(lambda v: change("effect", v))
            top.setMinimumHeight(54)
            bottom = button("Edit FX", lambda: self.effects(t))
        panel = col(
            title,
            top,
            dial("pan", "Pan"),
            box(
                toggle("mute", "M"),
                (
                    toggle("solo", "S")
                    if track
                    else toggle("bypass", "Dry" if not fx else "Off")
                ),
            ),
            box(None, meter, f, None),
            db,
            dest,
            bottom,
        )
        panel.setFixedWidth(132)
        panel.setObjectName("strip")
        panel.layout().setContentsMargins(7, 5, 7, 8)
        panel.layout().setSpacing(5)
        self.channels.addWidget(panel)

    def effects(self, t):
        dlg = QDialog(self)
        dlg.setWindowTitle("Channel processing • Live")
        form = QFormLayout()

        def setval(k, v):
            t[k] = v
            self.sync()

        for k in ["bypass", "gate", "comp"] + (
            ["FX 1 pre", "FX 2 pre"] if "audio" in t else []
        ):
            w = QCheckBox()
            w.setChecked(t.get(k, False))
            w.toggled.connect(lambda v, k=k: setval(k, v))
            form.addRow(k.title() + "-fader" if k.endswith("pre") else k.title(), w)
        if "effect" in t:
            div = combo(["Free", *bus.DIVISIONS])
            div.setCurrentText(t["division"])
            div.currentTextChanged.connect(lambda v: setval("division", v))
            form.addRow("Delay sync", div)
        ranges = [
            ("hp", 0, 500),
            ("low", -15, 15),
            ("mid", -15, 15),
            ("mid_hz", 100, 8000),
            ("high", -15, 15),
            ("gate_db", -90, 0),
            ("threshold", -60, 0),
            ("ratio", 1, 20),
            ("attack", 1, 250),
            ("release", 5, 1500),
            ("makeup", -12, 12),
            ("wet", 0, 100),
        ]
        if t is self.master:
            ranges.append(("limit_ms", 5, 1000))
        if "effect" in t:
            ranges = {
                "Reverb": [
                    ("size", 1, 100),
                    ("decay", 0.1, 10),
                    ("predelay", 0, 200),
                    ("damp", 0, 95),
                ],
                "Delay": [("delay", 10, 2000), ("feedback", 0, 94), ("damp", 0, 95)],
                "Width": [("width", 0, 200)],
            }.get(t["effect"], [("depth", 0, 100), ("hz", 0.1, 10)]) + ranges
        for k, lo, hi in ranges:
            w = number(t.get(k, E.defaults().get(k, 100)), lo, hi, 2)
            w.valueChanged.connect(lambda v, k=k: setval(k, v))
            form.addRow(k.replace("_", " ").title(), w)
        if "audio" in t:

            def point(clear=False):
                key = curve.currentData()
                pts = {} if clear else dict(t.get(key, []))
                if not clear:
                    if key == "automation":
                        gain, ok = QInputDialog.getDouble(
                            dlg,
                            "Volume automation",
                            "Gain at " + clock(self.timeline.pos) + " (dB)",
                            0,
                            -60,
                            12,
                            1,
                        )
                    else:
                        gain, ok = QInputDialog.getDouble(
                            dlg,
                            "FX automation",
                            "Send at " + clock(self.timeline.pos) + " (%)",
                            0,
                            0,
                            100,
                            1,
                        )
                    if not ok:
                        return
                    pts[round(self.timeline.pos, 4)] = (
                        10 ** (gain / 20) if key == "automation" else gain
                    )
                setval(key, sorted(pts.items()))
                automation.setText(f"{len(pts)} points")

            curve = QComboBox()
            for caption, key in [
                ("Volume", "automation"),
                ("Send A", "FX 1 curve"),
                ("Send B", "FX 2 curve"),
            ]:
                curve.addItem(caption, key)
            automation = label(f"{len(t.get('automation',[]))} points")
            curve.currentIndexChanged.connect(
                lambda: automation.setText(
                    f"{len(t.get(curve.currentData(),[]))} points"
                )
            )
            form.addRow("Automation", curve)
            form.addRow(
                automation,
                box(
                    button("Add at cursor", point), button("Clear", lambda: point(True))
                ),
            )
        content = QWidget()
        content.setLayout(form)
        layout = QVBoxLayout(dlg)
        layout.addWidget(scroll(content))
        layout.addWidget(button("Done", dlg.accept, True))
        dlg.resize(440, 550)
        dlg.exec()

    def presets(self):
        choice, ok = QInputDialog.getItem(
            self, "Mixer presets", "Settings", ["Save preset", "Load preset"], 0, False
        )
        if not ok:
            return
        save = choice.startswith("Save")
        path = pick(save, "Mixer preset (*.preset)")
        if not path:
            return
        if save:
            write_new(
                path,
                dict(
                    channels=[
                        {
                            k: v
                            for k, v in t.items()
                            if k
                            not in (
                                "audio",
                                "path",
                                "name",
                                "automation",
                                "FX 1 curve",
                                "FX 2 curve",
                            )
                        }
                        for t in self.tracks
                    ],
                    buses=self.buses,
                    master=self.master,
                ),
            )
        else:
            data = json.loads(Path(path).read_text(encoding="utf8"))
            if len(data["channels"]) != len(self.tracks):
                raise ValueError("Choose a preset with the same number of tracks")
            for t, v in zip(self.tracks, data["channels"]):
                t.update(
                    {
                        k: x
                        for k, x in v.items()
                        if k
                        not in (
                            "audio",
                            "path",
                            "name",
                            "automation",
                            "FX 1 curve",
                            "FX 2 curve",
                        )
                    }
                )
            self.master, self.buses = data["master"], data["buses"]
            self.mixbpm.setValue(self.master.get("bpm", 120))
            self.rebuild()

    def mixdown(self, dance=False):
        if not self.tracks:
            raise ValueError("Import tracks first")
        if dance:
            folder = ROOT / "Mixdowns"
            folder.mkdir(exist_ok=True)
            path = folder / f"Mix {time.time_ns()}.wav"
        else:
            path = self.export_path(
                "Studio Mix", self.mix.length / SR, self.mixbpm.value()
            )
        if path:
            snapshot = LiveMix()
            snapshot.configure(self.tracks, self.buses, self.master)

            def render():
                E.export_audio(path, snapshot.render(), SR)
                return Song(path) if dance else None

            self.job(
                "Rendering mix…",
                render,
                self.loaded if dance else lambda _: self.status.setText("Mix saved"),
            )

    def aligned(self):
        folder = QFileDialog.getExistingDirectory()
        if folder and self.tracks:
            E.aligned_export(self.tracks, Path(folder) / "Aligned tracks")

    def session_save(self):
        p = pick(True, "Session (*.mix)")
        if p:
            write_new(
                p,
                dict(
                    version=1,
                    tracks=[
                        {k: v for k, v in t.items() if k != "audio"}
                        for t in self.tracks
                    ],
                    buses=self.buses,
                    master=self.master,
                ),
            )

    def session_load(self):
        p = pick(False, "Session (*.mix)")
        if p:
            d = json.loads(Path(p).read_text(encoding="utf8"))
            if d["version"] != 1:
                raise ValueError("Unsupported session")
            for t in d["tracks"]:
                if not Path(t["path"]).is_file():
                    raise FileNotFoundError(t["path"])
                t["audio"] = E.decode(t["path"])[0]
            self.tracks = d["tracks"]
            self.buses = d["buses"]
            self.master = d["master"]
            self.mixbpm.setValue(self.master.get("bpm", 120))
            self.rebuild()

    def separation(self):
        self.pending = []
        self.model = combo(
            ["2 • Vocals / backing", "4 • Standard", "6 • Experimental guitar / piano"]
        )
        self.model.addItem("4 • Studio HQ (fine-tuned)")
        self.model.setMinimumWidth(235)
        self.model.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.model.setCurrentIndex(3)
        self.device = combo(["Auto", "cuda", "cpu"])
        self.device.setFixedWidth(100)
        self.hardware = label("Detecting GPU…", "tag")
        self.inventory = label("")
        self.model.currentIndexChanged.connect(self.model_status)
        self.model_status()
        threading.Thread(
            target=lambda: self.jobs.put(("hardware", models.gpu())), daemon=True
        ).start()
        self.passes = number(1, 1, 10, 0)
        self.test_start = number()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(600)
        self.results = QListWidget()
        self.results.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.out = ROOT / "Separations"
        self.qtext = label("No songs queued", "tag")
        return col(
            box(
                button("Song", self.queue_song),
                button("Folder", self.queue_folder),
                self.qtext,
                None,
                button("Clear queue", lambda: self.enqueue([])),
            ),
            box(
                self.model,
                self.device,
                "Passes",
                self.passes,
                "Start • s",
                self.test_start,
            ),
            box(
                button("Test 60 s", lambda: self.run_batch(True)),
                button("Run queue", lambda: self.run_batch(False), True),
                button("Cancel", self.cancel_job),
                None,
            ),
            box(
                self.hardware,
                None,
                self.inventory,
                button("Verify / download", self.download_models),
                button("Get all", lambda: self.download_models(True)),
            ),
            self.log,
            self.results,
            box(
                button(
                    "Audition",
                    lambda: self.preview_path(self.results.currentItem().text()),
                ),
                button("Compare source", self.compare_source),
                button("Drum guides", self.drums),
                button("Organ review", self.sustained),
                button(
                    "Send selected to mixer",
                    lambda: self.import_paths(
                        [x.text() for x in self.results.selectedItems()]
                    ),
                ),
                None,
            ),
        )

    def model_key(self):
        return ["htdemucs", "htdemucs", "htdemucs_6s", "htdemucs_ft"][
            self.model.currentIndex()
        ]

    def model_status(self):
        files = models.FILES[self.model_key()]
        self.inventory.setText(
            f"{sum((models.CACHE/f).is_file() for f in files)}/{len(files)} cached"
        )

    def download_models(self, all_models=False):
        if self.busy:
            raise ValueError("Wait for the active job")
        self.cancel.clear()
        selected = list(models.FILES) if all_models else [self.model_key()]

        def done(ok):
            self.model_status()
            self.status.setText("Verified" if ok else "Cancelled")

        self.job(
            "Checking model files…",
            lambda: models.ensure(
                selected, self.cancel, lambda m: self.jobs.put(("log", m))
            ),
            done,
        )

    def sustained(self):
        p = self.results.currentItem()
        if not p:
            raise ValueError("Select Other or another instrument stem")
        src = p.text()
        dest = self.out / ("Sustained guides " + str(time.time_ns()))
        self.log.appendPlainText(
            "Experimental sustained-harmonic guide. Organ, keys, vocals and held guitar notes can overlap."
        )
        self.job(
            "Estimating sustained harmonics…",
            lambda: A.sustained_layers(src, dest),
            self.results.addItems,
        )

    def drums(self):
        p = self.results.currentItem()
        if not p:
            raise ValueError("Choose a separated drum stem")
        src = p.text()
        dest = self.out / ("Drum guides " + str(time.time_ns()))
        self.job(
            "Estimating transient layers…",
            lambda: A.drum_layers(src, dest),
            self.results.addItems,
        )

    def compare_source(self):
        item = self.results.currentItem()
        if not item:
            raise ValueError("Select an extraction result")
        manifest = Path(item.text()).parent.parent / "complete.json"
        if not manifest.is_file():
            raise ValueError("Select a Demucs stem")
        meta = json.loads(manifest.read_text())

        def read():
            a = E.decode(meta["source"])[0]
            return (
                a
                if meta["start"] is None
                else E.trim(a, SR, meta["start"], min(meta["end"], len(a) / SR))
            )

        self.job("Reading source…", read, self.listen)

    def enqueue(self, items):
        self.pending = items
        self.qtext.setText(f"{len(items)} queued")
        self.go("AI Separation")
        self.log.setPlainText("\n".join(i[3] for i in items))

    def queue_song(self):
        p = pick()
        if p:
            self.enqueue(self.pending + [(Path(p), None, None, Path(p).stem)])

    def queue_folder(self):
        folder = QFileDialog.getExistingDirectory()
        if folder:
            self.enqueue(
                [(p, None, None, p.stem) for p in B.scan(folder, True, self.out)]
            )

    def cancel_job(self):
        self.cancel.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def run_batch(self, test):
        if self.busy or not self.pending:
            raise ValueError("Queue audio and wait for the active job")
        items = self.pending[:]
        model = self.model_key()
        if test:
            p, a, b, n = items[0]
            x = (a or 0) + self.test_start.value()
            y = min(b or B.duration(p), x + 60)
            if y <= x:
                raise ValueError("Start is past the end")
            items = [(p, x, y, n + " test")]
        self.cancel.clear()
        args = (
            items,
            self.out,
            model,
            self.device.currentText(),
            str(int(self.passes.value())),
            self.model.currentIndex() == 0,
            self.cancel,
            lambda k, v: self.jobs.put((k, v)),
            lambda p: setattr(self, "proc", p),
        )

        def done(result):
            paths, errors, cancelled = result
            self.results.clear()
            self.results.addItems(list(map(str, paths)))
            self.results.selectAll() if len(items) == 1 else None
            self.status.setText(
                "Cancelled"
                if cancelled
                else f"{len(paths)} stems   •   {len(errors)} failures"
            )

        self.log.appendPlainText(f"{model}  {args[3]}  ×{args[4]}")

        def run():
            log = lambda m: self.jobs.put(("log", m))
            if not models.ensure([model], self.cancel, log):
                return [], [], True
            device = "cuda" if args[3] != "cpu" and models.gpu() else "cpu"
            log(
                "Processing on "
                + device
                + (
                    " • GPU unavailable, using CPU"
                    if args[3] == "cuda" and device == "cpu"
                    else ""
                )
            )
            return B.run(*args[:3], device, *args[4:])

        self.job(
            "Checking models and separating…",
            run,
            lambda result: (self.model_status(), done(result)),
        )

    def sets(self):
        self.setwave = Wave()
        self.setwave.seek.connect(self.place)
        self.points = QLineEdit()
        self.points.setPlaceholderText("Comma-separated seconds")
        self.points.textChanged.connect(self.mark_points)
        self.setpath = None
        return col(
            box(
                button("Open set", self.open_set, True),
                button("Suggest quiet gaps", self.gaps),
                button("Add marker", self.add_point),
                button("Preview here", self.preview_set),
                None,
            ),
            self.setwave,
            "Review boundaries   /   seconds",
            self.points,
            box(
                button("Queue whole set", lambda: self.send_set(False)),
                button("Approve and queue songs", lambda: self.send_set(True), True),
                None,
            ),
        )

    def place(self, t):
        self.setwave.pos = t
        self.setwave.update()

    def open_set(self):
        p = pick()
        if p:
            self.load_set(p)

    def load_set(self, p):
        def loaded(a):
            self.setpath = p
            self.setwave.load([a])
            self.setwave.length = len(a) / 4000
            self.setwave.data[0] = (
                self.setwave.data[0][0],
                self.setwave.data[0][1] * SR / 4000,
            )
            self.points.clear()
            self.status.setText(Path(p).name[:64])

        self.job("Building overview…", lambda: E.decode(p, 4000, 1)[0], loaded)

    def markers(self):
        return [float(x) for x in self.points.text().split(",") if x.strip()]

    def mark_points(self):
        try:
            self.setwave.markers = self.markers()
            self.setwave.update()
        except ValueError:
            pass

    def add_point(self):
        self.points.setText(
            ", ".join(map(str, sorted(self.markers() + [round(self.setwave.pos, 3)])))
        )

    def gaps(self):
        p = self.setpath
        self.job(
            "Finding gaps…",
            lambda: B.split_candidates(p),
            lambda xs: self.points.setText(", ".join(f"{x:.3f}" for x in xs)),
        )

    def preview_set(self):
        x = max(0, self.setwave.pos - 3)
        a = E.run_hidden(
            [
                E.exe("ffmpeg"),
                "-nostdin",
                "-v",
                "error",
                "-ss",
                str(x),
                "-i",
                str(self.setpath),
                "-t",
                "10",
                "-f",
                "f32le",
                "-ac",
                "2",
                "-ar",
                str(SR),
                "pipe:1",
            ],
            capture_output=True,
            check=True,
        )
        self.listen(
            np.frombuffer(a.stdout, dtype="<f4").reshape(-1, 2), self.setwave, x
        )

    def send_set(self, split):
        if not self.setpath:
            raise ValueError("Open a set first")
        names = None
        if self.side == self.setpath and split:
            names = self.album.toPlainText().strip().splitlines()[1:]
        self.enqueue(B.sections(self.setpath, self.markers() if split else [], names))

    def restore(self):
        self.preset = combo(list(E.RESTORE_PRESETS))
        self.preset.setCurrentText("Natural")
        self.wet = number(50, 0, 100, 0)
        self.hum = number(60, 50, 60, 0)
        self.rwave = Wave()
        self.rwave.seek.connect(self.restore_seek)
        self.rwave.select.connect(lambda a,b:self.restore_seek(a))
        self.tail = number(0, 0, 100, 0)
        self.rest_fx = E.defaults()
        self.raw = None
        self.cleaned = None
        self.preset.currentTextChanged.connect(
            lambda k: self.wet.setValue(E.RESTORE_PRESETS[k]["wet"])
        )
        return col(
            box(
                button("Open recording", self.open_raw),
                self.preset,
                "Wet %",
                self.wet,
                "Hum Hz",
                self.hum,
                button("Render", self.clean, True),
                None,
            ),
            box(
                "Late reverb reduction • experimental %",
                self.tail,
                button("EQ and dynamics", lambda: self.effects(self.rest_fx)),
                None,
            ),
            self.rwave,
            box(
                button("A   Original", lambda: self.restore_play(self.raw)),
                button("B   Matched", self.matched),
                button("Export render", lambda: export(self.cleaned)),
                None,
            ),
        )

    def restore_seek(self,pos):
        self.rwave.pos=pos;self.rwave.update()
        if self.current and self.current[1] is self.rwave:self.monitor.seek(pos)

    def restore_play(self,a):
        if a is None:raise ValueError("Open or render audio first")
        pos=self.rwave.pos
        self.listen(a,self.rwave);self.monitor.seek(pos)

    def open_raw(self):
        self.load_raw(pick())

    def load_raw(self, p):

        def ready(a):
            self.raw = a
            self.cleaned = None
            self.rwave.load([a])

        if p:
            self.job("Reading…", lambda: E.decode(p)[0], ready)

    def clean(self):
        options = dict(
            E.RESTORE_PRESETS[self.preset.currentText()],
            wet=self.wet.value(),
            hum_hz=self.hum.value(),
        )

        def ready(a):
            self.cleaned = a
            pos,zoom,offset=self.rwave.pos,self.rwave.zoom,self.rwave.offset
            self.rwave.load([a]);self.rwave.pos=pos;self.rwave.zoom=zoom;self.rwave.offset=offset
            self.matched()

        if self.raw is None:
            raise ValueError("Open audio first")
        raw = self.raw
        fx = dict(self.rest_fx)
        tail = self.tail.value()

        def process():
            wet = options.pop("wet") / 100
            if not wet:
                return raw
            a = E.restore(raw, SR, dict(options, wet=100))
            a = A.reduce_tail(a, tail)
            from console_fx import Strip

            a = Strip(SR).process(a, fx)
            return raw * (1 - wet) + a * wet

        self.job("Restoring…", process, ready)

    def matched(self):
        a = self.cleaned
        gain = min(
            np.linalg.norm(self.raw) / max(np.linalg.norm(a), 1e-9),
            1 / max(np.max(abs(a)), 1e-9),
        )
        self.restore_play(a * gain)

    def detect(self):
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["File", "Review label", "Evidence"])
        self.table.horizontalHeader().setStretchLastSection(True)
        return col(
            box(
                button("Analyze WAVs", self.classify, True),
                button(
                    "Listen",
                    lambda: self.preview_path(
                        self.table.item(self.table.currentRow(), 0).text()
                    ),
                ),
                button("Approve labels", self.approve),
                button("Build session", self.build_session),
                None,
            ),
            self.table,
        )

    def classify(self):
        paths = QFileDialog.getOpenFileNames(self, "Select tracks", "", "WAV (*.wav)")[
            0
        ]

        def ready(rows):
            self.table.setRowCount(len(rows))
            for i, (p, d) in enumerate(rows):
                for j, value in enumerate([p, d["label"], d["evidence"]]):
                    item = QTableWidgetItem(str(value))
                    if j != 1:
                        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                    self.table.setItem(i, j, item)
            self.table.resizeColumnsToContents()

        if paths:
            self.job(
                "Sampling recordings…",
                lambda: [(p, E.analyze(p)) for p in paths],
                ready,
            )

    def rows(self):
        return [
            [self.table.item(i, j).text() for j in range(3)]
            for i in range(self.table.rowCount())
        ]

    def approve(self):
        with self.db:
            self.db.executemany(
                "insert or replace into labels values(?,?,?)", self.rows()
            )
        self.go("Music Library")

    def build_session(self):
        if self.rows():
            self.import_paths(*list(zip(*self.rows()))[:2])

    def library(self):
        self.query = QLineEdit()
        self.query.setPlaceholderText("Find a label or source path")
        self.query.textChanged.connect(self.search)
        self.library_rows = QListWidget()
        return col(
            self.query,
            self.library_rows,
            box(
                button("Listen", lambda: self.preview_path(self.chosen())),
                button("Edit song", self.from_library),
                button("Add to mix", lambda: self.import_paths([self.chosen()])),
                None,
            ),
        )

    def search(self):
        self.library_rows.clear()
        term = "%" + self.query.text() + "%"
        for path, name in self.db.execute(
            "select path,label from labels where label like ? or path like ? order by label",
            (term, term),
        ):
            item = QListWidgetItem(f"{name}     •     {path}")
            item.setData(Qt.UserRole, path)
            self.library_rows.addItem(item)

    def chosen(self):
        return self.library_rows.currentItem().data(Qt.UserRole)

    def from_library(self):
        p = self.chosen()
        self.go("Dance Editor")
        self.job("Loading…", lambda: Song(p), self.loaded)

    def preview_path(self, p):
        self.job("Loading…", lambda: E.decode(p)[0], self.listen)

    def vinyl(self):
        self.level = label("Input idle", "tag")
        self.hz = combo(["96000", "48000", "44100"])
        self.side = None
        self.album = QPlainTextEdit()
        self.album.setPlaceholderText(
            "Album name on first line, then one title per track. Review before saving."
        )
        return col(
            "Stereo capture   /   24-bit PCM WAV   /   default input",
            box(
                "Sample rate",
                self.hz,
                button("Record side", self.record, True),
                button("Finish side", self.finish_side),
                None,
            ),
            self.level,
            box(
                button("Review boundaries in Live Sets", self.review_side),
                button("Restore side", self.restore_side),
                None,
            ),
            box(
                button("Read label photo", self.photo),
                button("Confirm and save notes", self.save_album),
                "Local OCR requires Tesseract",
                None,
            ),
            self.album,
            None,
        )

    def restore_side(self):
        if self.capture or not self.side:
            raise ValueError("Finish recording first")
        self.go("Restoration")
        self.load_raw(self.side)

    def photo(self):
        p = pick(False, "Label (*.png *.jpg *.jpeg *.tif)")
        if p:
            self.job(
                "Reading photo locally…",
                lambda: A.read_cover(p),
                self.album.setPlainText,
            )

    def save_album(self):
        if self.capture or not self.side:
            raise ValueError("Finish recording first")
        lines = self.album.toPlainText().strip().splitlines()
        if not lines:
            raise ValueError("Enter album and track names")
        write_new(
            self.side + ".json",
            dict(album=lines[0], tracks=lines[1:], source=self.side),
        )
        self.status.setText("Saved notes beside the raw side")

    def record(self):
        import sounddevice as sd

        if self.capture:
            return
        p = pick(True, "WAV (*.wav)")
        if not p:
            return
        rate = int(self.hz.currentText())
        sd.check_input_settings(channels=2, samplerate=rate, dtype="float32")
        self.file = E.sf.SoundFile(p, "x", rate, 2, subtype="PCM_24")
        self.rec = A.Capture(self.file)
        self.side = None
        try:
            self.capture = sd.InputStream(
                samplerate=rate, channels=2, dtype="float32", callback=self.rec.callback
            )
            self.capture.start()
            self.side = p
        except Exception:
            self.finish_side()
            raise

    def finish_side(self):
        if self.capture:
            self.capture.stop()
            self.capture.close()
            self.capture = None
        if hasattr(self, "rec"):
            self.rec.finish()
            self.level.setText("Stopped   " + self.rec.warning)

    def review_side(self):
        if not self.side or self.capture:
            raise ValueError("Finish recording first")
        self.go("Live Sets")
        self.load_set(self.side)

    def update_check(self):
        if self.capture or self.busy:
            raise ValueError("Finish your current job or recording before updating.")
        channel = "preview"

        def done(result):
            if not result:
                self.status.setText("Already current")
                QMessageBox.information(self, "Stem Studio", "You have the latest approved version.")
                return
            stage, m = result
            self.update_restart("install", stage, m["version"])

        self.job(
            "Checking approved feed…",
            lambda: U.check(Path(__file__).parent, channel=channel),
            done,
        )

    def update_restart(self, action, stage=None, version="previous version"):
        if self.busy or self.capture:
            if stage:
                shutil.rmtree(stage, ignore_errors=True)
            raise ValueError("Finish all jobs and recordings first")
        root = Path(__file__).resolve().parent
        if action == "rollback" and not any(
            s["status"] in ("complete", "pending") for _, s in U.backups(root)
        ):
            raise ValueError("No local updater backup")
        prompt=QMessageBox(self)
        prompt.setWindowTitle("Stem Studio update")
        prompt.setText(f"{version} is ready." if action=="install" else "Restore the previous version?")
        prompt.setInformativeText("Save your work and close other Stem Studio windows first. Your recordings, AI models and runtime are retained.")
        accept=prompt.addButton("Install & restart" if action=="install" else "Restore & restart",QMessageBox.AcceptRole)
        cancel=prompt.addButton(QMessageBox.Cancel)
        prompt.setDefaultButton(cancel)
        prompt.exec()
        if prompt.clickedButton() is accept:
            U.restart(self, action, stage, root)
        elif stage:
            shutil.rmtree(stage, ignore_errors=True)

    def settings(self):
        import importlib.util

        self.channel = combo(["Preview"])

        return col(
            label("Gilbert Collective   /   Preview 5.4", "tag"),
            "Audio runtime   •   44.1 kHz stereo editing",
            *[
                f"{n}    {'Available' if importlib.util.find_spec(n) else 'Unavailable'}"
                for n in ["sounddevice", "librosa", "torch", "demucs"]
            ],
            "FFmpeg    " + ("Available" if shutil.which("ffmpeg") else "Unavailable"),
            "HTTPS updates   /   Gilbert Collective release service",
            box(
                self.channel,
                button("Check for updates", self.update_check),
                button("Restore backup", lambda: self.update_restart("rollback")),
                None,
            ),
            button("Open classic workspace", self.classic),
            None,
        )


def main():
    app = QApplication(sys.argv)
    w = Studio()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
