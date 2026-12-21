"""Qt Audio Downloader workspace."""
from pathlib import Path
import queue, re, shutil, threading
from PySide6.QtCore import Qt,QTimer,QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import *
from audio_downloader import Downloader,Request,FORMATS,BITRATES

class DownloaderPage(QWidget):
    def __init__(self,owner,root):
        super().__init__()
        self.owner=owner;self.engine=Downloader(root/"Downloader");self.cancel=threading.Event();self.events=queue.Queue()
        self.active=False
        layout=QVBoxLayout(self);layout.setContentsMargins(0,0,0,0)
        self.status=QLabel("Engine ready" if self.engine.installed() else "Install the audio downloader engine to begin.")
        self.status.setObjectName("tag")
        def btn(t,f,primary=False):
            b=QPushButton(t);b.setObjectName("primary" if primary else "");b.clicked.connect(lambda:self.guard(f));return b
        self.setup_btn=btn("Install / update engine",self.setup)
        top=QHBoxLayout();top.addWidget(self.status,1);top.addWidget(self.setup_btn);layout.addLayout(top)
        self.urls=QPlainTextEdit();self.urls.setPlaceholderText("Paste one video or playlist URL per line");self.urls.setMaximumHeight(100)
        layout.addWidget(self.urls)
        self.meta=QLabel(" ");self.meta.setWordWrap(True);layout.addWidget(self.meta)
        row=QHBoxLayout();self.fmt=QComboBox();self.fmt.addItems([x.upper() for x in FORMATS])
        self.quality=QComboBox();self.quality.addItems([x+" kbps" for x in BITRATES]);self.quality.setCurrentIndex(3)
        self.playlist=QCheckBox("Include playlist")
        self.fmt.currentIndexChanged.connect(lambda i:self.quality.setEnabled(i==0))
        for w in (QLabel("Format"),self.fmt,QLabel("MP3 quality"),self.quality,self.playlist):row.addWidget(w)
        row.addStretch();layout.addLayout(row)
        row=QHBoxLayout()
        row.addWidget(QLabel("Download"))
        self.full=QPushButton("Full recording");self.full.setCheckable(True);self.full.setChecked(True)
        self.trim=QPushButton("Custom time range");self.trim.setCheckable(True)
        self.range_modes=QButtonGroup(self);self.range_modes.setExclusive(True)
        self.range_modes.addButton(self.full);self.range_modes.addButton(self.trim)
        row.addWidget(self.full);row.addWidget(self.trim);row.addStretch();layout.addLayout(row)
        self.range_fields=QWidget();fields=QHBoxLayout(self.range_fields);fields.setContentsMargins(0,0,0,0)
        self.start=QDoubleSpinBox();self.end=QDoubleSpinBox()
        for w in (self.start,self.end):w.setRange(0,86400);w.setDecimals(1);w.setSuffix(" s")
        self.end.setValue(60)
        for w in (QLabel("Start"),self.start,QLabel("End"),self.end):fields.addWidget(w)
        fields.addStretch();layout.addWidget(self.range_fields);self.range_fields.hide()
        self.trim.toggled.connect(self.range_fields.setVisible)
        self.trim.toggled.connect(lambda on:self.playlist.setEnabled(not on))
        self.trim.toggled.connect(lambda on:self.playlist.setChecked(False) if on else None)
        row=QHBoxLayout();self.directory=QLineEdit(str(owner.prefs.value("audio_download_folder",str(root/"Downloads"))))
        row.addWidget(QLabel("Save to"));row.addWidget(self.directory,1);row.addWidget(btn("Browse",self.browse));row.addWidget(btn("Open folder",self.folder));layout.addLayout(row)
        self.permission=QPushButton("Confirm permission to download")
        self.permission.setCheckable(True)
        self.permission.toggled.connect(lambda checked:self.permission.setText("Permission confirmed" if checked else "Confirm permission to download"))
        layout.addWidget(self.permission,alignment=Qt.AlignLeft)
        row=QHBoxLayout();self.inspect_btn=btn("Inspect link",self.inspect);self.download_btn=btn("Download audio",self.download,True);self.cancel_btn=btn("Cancel",self.cancel.set);self.cancel_btn.setEnabled(False)
        for b in (self.inspect_btn,self.download_btn,self.cancel_btn):row.addWidget(b)
        row.addStretch();layout.addLayout(row)
        self.progress=QProgressBar();self.progress.setRange(0,100);layout.addWidget(self.progress)
        self.log=QPlainTextEdit();self.log.setReadOnly(True);self.log.setMaximumBlockCount(500);self.log.setMinimumHeight(100);layout.addWidget(self.log,1)
        layout.addWidget(QLabel("Downloaded audio"))
        self.results=QListWidget();self.results.setMinimumHeight(90);layout.addWidget(self.results,1)
        row=QHBoxLayout()
        for title,mode in (("Dance Editor","dance"),("Mastering","master"),("AI Separation","stems"),("Music Library","library")):
            row.addWidget(btn(title,lambda m=mode:self.send(m)))
        row.addStretch();layout.addLayout(row)
        self.timer=QTimer(self);self.timer.timeout.connect(self.drain);self.timer.start(100)

    def guard(self,fn):
        try:fn()
        except Exception as e:QMessageBox.warning(self,"Audio Downloader",str(e))

    def browse(self):
        path=QFileDialog.getExistingDirectory(self,"Save downloaded audio",self.directory.text())
        if path:self.directory.setText(path)

    def folder(self):
        p=Path(self.directory.text()).expanduser()
        if p.is_dir():QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.resolve())))
        else:raise ValueError("Download folder doesn't exist yet.")

    def request(self):
        if not self.permission.isChecked():
            self.permission.setFocus();raise ValueError("Click Confirm permission to download above Download audio, then try again.")
        if not self.directory.text().strip():raise ValueError("Choose an output folder.")
        return Request(tuple(x.strip() for x in self.urls.toPlainText().splitlines() if x.strip()),
            Path(self.directory.text()).expanduser(),self.fmt.currentText().lower(),self.quality.currentText().split()[0],
            self.playlist.isChecked(),self.start.value() if self.trim.isChecked() else None,self.end.value() if self.trim.isChecked() else None).validate()

    def emit(self,x):self.events.put(("log",x))
    def completed(self,path):self.events.put(("file",str(path)))

    def drain(self):
        while not self.events.empty():
            key,x=self.events.get()
            if key=="file":
                item=QListWidgetItem(Path(x).name);item.setData(Qt.UserRole,x);self.results.addItem(item);self.results.setCurrentItem(item);continue
            self.log.appendPlainText(x)
            m=re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%",x)
            if m:self.progress.setValue(min(100,int(float(m.group(1)))))

    def launch(self,title,work,done):
        if self.owner.busy or self.active:raise ValueError("Wait for the current job.")
        self.active=True;self.cancel.clear();self.progress.setValue(0);self.log.clear()
        self.setup_btn.setEnabled(False);self.inspect_btn.setEnabled(False);self.download_btn.setEnabled(False);self.cancel_btn.setEnabled(True)
        self.status.setText(title)
        def run():
            try:return (True,work())
            except InterruptedError:return (False,"Cancelled")
            except Exception as e:return (False,str(e))
        def finish(result):
            self.drain();self.active=False
            for b in (self.setup_btn,self.inspect_btn,self.download_btn):b.setEnabled(True)
            self.cancel_btn.setEnabled(False)
            success,value=result
            if success:done(value)
            else:self.status.setText(str(value));self.emit(str(value))
        self.owner.job(title,run,finish)

    def setup(self):
        self.launch("Installing / updating isolated downloader engine…",lambda:self.engine.setup(self.cancel,self.emit),lambda _:self.status.setText("Engine ready."))
    def inspect(self):
        r=self.request()
        def done(data):
            if data.get("entries") is not None:self.meta.setText(f"{data.get('title','Playlist')} • {len(data['entries'])} entries")
            else:
                n=data.get("duration")
                self.meta.setText(f"{data.get('title','Unknown title')} • {data.get('artist') or data.get('uploader','Unknown artist')} • {int(n)//60}:{int(n)%60:02d}" if isinstance(n,(int,float)) else data.get("title","Unknown title"))
            self.status.setText("Link inspected.")
        self.launch("Reading link metadata…",lambda:self.engine.inspect(r,self.cancel,self.emit),done)
    def download(self):
        r=self.request();self.owner.prefs.setValue("audio_download_folder",str(r.directory))
        def done(failed):
            self.status.setText("Cancelled" if self.cancel.is_set() else f"Completed with {len(failed)} failed link(s)" if failed else "Download complete")
        self.launch("Downloading audio…",lambda:self.engine.download(r,self.cancel,self.emit,self.completed),done)
    def send(self,mode):
        if self.owner.busy:raise ValueError("Wait for the current job.")
        item=self.results.currentItem()
        if not item:raise ValueError("Select a finished download first.")
        p=Path(item.data(Qt.UserRole))
        if not p.is_file():raise ValueError("Downloaded file no longer exists.")
        if mode=="dance":self.owner.job("Decoding…",lambda:self.owner.load_download_song(p),self.owner.loaded)
        elif mode=="master":
            self.owner.go("Mastering Studio");self.owner.mastering_page.load_path(p)
        elif mode=="stems":self.owner.enqueue(self.owner.pending+[(p,None,None,p.stem)])
        elif mode=="library":
            with self.owner.db:self.owner.db.execute("insert or replace into labels values(?,?,?)",(str(p),p.stem,"Audio Downloader"))
            self.owner.go("Music Library")
