"""Mastering workspace for the main Qt Studio; all file jobs run off the GUI thread."""
from dataclasses import asdict
from pathlib import Path
import math
import json
import tempfile
import threading

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton, QComboBox,
    QDoubleSpinBox, QCheckBox, QGroupBox, QTabWidget, QSlider, QFileDialog,
    QMessageBox, QLineEdit, QSizePolicy, QInputDialog,
)
import mastering as M


def row(*controls):
    w=QWidget(); l=QHBoxLayout(w); l.setContentsMargins(0,0,0,0)
    for c in controls:
        if c is None: l.addStretch()
        else: l.addWidget(QLabel(c) if isinstance(c,str) else c)
    return w


def fmt(x,unit):
    return f"{x:.1f} {unit}" if math.isfinite(x) else "—"


class Display(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(132)
        self.before=self.after=None

    def set_audio(self,before,after=None):
        self.before=M.spectrum(before) if before is not None else None
        self.after=M.spectrum(after) if after is not None else None
        self.update()

    def paintEvent(self,event):
        p=QPainter(self); p.fillRect(self.rect(),QColor("#151e29"))
        w,h=self.width(),self.height(); left=38; right=w-14; top=9; bottom=h-23
        p.setPen(QColor("#506172"))
        for db in (0,-20,-40,-60):
            y=int(top-db*(bottom-top)/75)
            p.drawLine(left,y,right,y);p.drawText(4,y+4,str(db))
        for hz in (50,100,200,500,1000,2000,5000,10000):
            x=int(left+math.log(hz/25)/math.log(20000/25)*(right-left))
            p.drawLine(x,top,x,bottom)
            p.drawText(x-10,h-5,f"{hz//1000}k" if hz>=1000 else str(hz))
        for values,color in ((self.before,"#96a9b9"),(self.after,"#38ce89")):
            if values is None: continue
            p.setPen(QPen(QColor(color),2))
            prev=None
            for i,v in enumerate(values):
                x=int(left+i*(right-left)/(len(values)-1)); y=int(top-float(v)*(bottom-top)/75)
                if prev:p.drawLine(*prev,x,y)
                prev=(x,y)
        p.end()


class MasteringPage(QWidget):
    def __init__(self,owner):
        super().__init__()
        self.owner=owner
        self.path=None; self.info=None; self.stats=None; self.result=None
        self.cache=None; self.rendered_settings=None
        self.controls={}; self.eq=[]; self.param=[]; self.loading=False
        self.history=[]; self.redo_stack=[]; self.batch_cancel=threading.Event()
        layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0)
        self.file=QLineEdit(); self.file.setReadOnly(True); self.file.setPlaceholderText("Open a WAV, MP3 or other audio recording")
        self.file.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred)
        layout.addWidget(row(self.file,self.btn("Open recording",self.open),self.btn("Analyze",self.analyze)))
        self.meta=QLabel("Choose a recording to measure its loudness.");self.meta.setObjectName("tiny")
        layout.addWidget(self.meta)
        stats=QGroupBox("LOUDNESS  /  BEFORE & AFTER"); g=QGridLayout(stats)
        self.values={}
        for j,name in enumerate(("","Integrated","True peak","Sample peak","RMS","Range (LRA)","Crest")):
            g.addWidget(QLabel(name),0,j)
        for i,name in enumerate(("Original","Master"),1):
            g.addWidget(QLabel(name),i,0)
            self.values[name]=[]
            for j in range(1,7):
                lab=QLabel("—");lab.setObjectName("gain");g.addWidget(lab,i,j);self.values[name].append(lab)
        self.note=QLabel("Limiter on • protects individual transients without reducing the entire recording to match one peak.");self.note.setWordWrap(True);self.note.setObjectName("tag")
        g.addWidget(self.note,3,0,1,7);layout.addWidget(stats)
        self.preset=QComboBox();self.preset.addItems([*M.PRESETS,"Custom"])
        self.preset.currentTextChanged.connect(self.apply_preset)
        layout.addWidget(row("Preset",self.preset,self.btn("Save custom",self.save_preset),self.btn("Load custom",self.load_preset),None,self.btn("Undo",self.undo),self.btn("Redo",self.redo),self.btn("Reset",lambda:self.set_settings(M.Settings(),True))))
        tabs=QTabWidget();layout.addWidget(tabs)
        levels=QWidget();gl=QGridLayout(levels)
        self.add_choice(gl,0,"Mode","mode",["Loudness","Peak","Manual"])
        self.add_num(gl,1,"Target loudness (LUFS)","target",-30,-5,-9,.5)
        self.add_num(gl,2,"True peak ceiling (dBTP)","ceiling",-6,-.1,-1,.1)
        self.add_num(gl,3,"Manual gain (dB)","gain",-60,60,0,.5)
        limit=self.check("Look-ahead peak limiter","limiter",True);gl.addWidget(limit,0,2,1,2)
        tip=QLabel("Loudness mode sets overall gain. Peak mode matches the highest peak. Manual mode applies your gain. The limiter protects loud transients; disable it for constant gain only.")
        tip.setWordWrap(True);tip.setMinimumWidth(220);gl.addWidget(tip,1,2,3,2);gl.setColumnStretch(3,1)
        tabs.addTab(levels,"Volume")
        eq=QWidget();el=QVBoxLayout(eq);eqrow=QHBoxLayout()
        for freq in M.BANDS:
            c=QWidget();v=QVBoxLayout(c);v.setContentsMargins(2,2,2,2)
            title=QLabel(f"{freq/1000:g}k" if freq>=1000 else str(freq)); title.setAlignment(Qt.AlignCenter);v.addWidget(title)
            slider=QSlider(Qt.Vertical);slider.setRange(-12,12);slider.setValue(0);slider.setTickInterval(6);slider.setTickPosition(QSlider.TicksBothSides);slider.setFixedHeight(100)
            amount=QLabel("0 dB");amount.setAlignment(Qt.AlignCenter)
            v.addWidget(slider,alignment=Qt.AlignCenter);v.addWidget(amount)
            slider.valueChanged.connect(lambda x,lab=amount:(lab.setText(f"{x:+d} dB"),self.changed()))
            slider.setToolTip(f"{freq} Hz • double-click not required; reset EQ below")
            self.eq.append(slider);eqrow.addWidget(c,1)
        el.addLayout(eqrow);el.addWidget(row(None,self.btn("Flat EQ",self.flat)))
        tabs.addTab(eq,"Graphic EQ")
        param=QWidget();pg=QGridLayout(param)
        for j,txt in enumerate(("Band","Frequency (Hz)","Gain (dB)","Q")):pg.addWidget(QLabel(txt),0,j)
        for i,(f,g,q) in enumerate(M.Settings().parametric,1):
            pg.addWidget(QLabel(str(i)),i,0);widgets=[]
            for j,(lo,hi,value,step) in enumerate(((20,20000,f,10),(-12,12,g,.5),(.2,12,q,.1)),1):
                c=self.spin(lo,hi,value,step);pg.addWidget(c,i,j);widgets.append(c)
            self.param.append(widgets)
        tabs.addTab(param,"Parametric EQ")
        dynamics=QWidget();dg=QGridLayout(dynamics)
        dg.addWidget(self.check("Compressor","compressor",False),0,0,1,2)
        for i,(label,key,lo,hi,val,step) in enumerate([
            ("Threshold (dB)","threshold",-60,0,-18,1),("Ratio","ratio",1,10,2,.1),
            ("Attack (ms)","attack",1,200,20,1),("Release (ms)","release",10,2000,150,10)],1):
            self.add_num(dg,i,label,key,lo,hi,val,step)
        self.add_num(dg,0,"Bass boost (dB)","bass",-12,12,0,.5,2)
        self.add_num(dg,1,"Stereo width (%)","width",0,200,100,5,2)
        self.add_num(dg,2,"Balance (L/R %)","balance",-100,100,0,5,2)
        tabs.addTab(dynamics,"Dynamics & stereo")
        repair=QWidget();rg=QGridLayout(repair)
        self.add_choice(rg,0,"Hum removal (Hz)","hum",["0","50","60"])
        self.add_num(rg,1,"Noise reduction (dB)","noise",0,24,0,1)
        rg.addWidget(self.check("De-clip (experimental)","declip",False),2,0,1,2)
        rg.addWidget(self.check("Trim leading/trailing silence","trim",False),0,2,1,2)
        self.add_num(rg,1,"Fade in (sec)","fade_in",0,30,0,.1,2)
        self.add_num(rg,2,"Fade out (sec)","fade_out",0,30,0,.1,2)
        tabs.addTab(repair,"Cleanup & fades")
        self.display=Display();layout.addWidget(row("EXCERPT SPECTRUM  •  relative shape",None,"Gray: original    Green: master"))
        layout.addWidget(self.display)
        self.start=QDoubleSpinBox();self.start.setDecimals(1);self.start.setRange(0,0);self.start.setSingleStep(10);self.start.setSuffix(" s")
        self.match=QCheckBox("Level-matched A/B");self.match.setToolTip("Attenuates the louder excerpt for comparison only; export is unchanged.")
        layout.addWidget(row("Preview start",self.start,self.match,None,self.btn("Original",lambda:self.preview(False)),self.btn("Master",lambda:self.preview(True),True),self.btn("Stop",owner.stop)))
        self.format=QComboBox();self.format.addItems(["WAV","MP3","FLAC","M4A"])
        self.cancel_btn=self.btn("Stop after current file",self.batch_cancel.set);self.cancel_btn.setEnabled(False)
        layout.addWidget(row(self.btn("Render / measure",self.render_only),None,"Export",self.format,self.btn("Save mastered copy",self.export,True),self.btn("Batch master",self.batch),self.cancel_btn))
        self.last=self.settings()
        self.refresh_mode()

    def btn(self,text,fn,primary=False):
        b=QPushButton(text)
        if primary:b.setObjectName("primary")
        b.clicked.connect(lambda:self.guard(fn));return b

    def guard(self,fn):
        try:fn()
        except Exception as e:QMessageBox.warning(self,"Mastering Studio",str(e))

    def spin(self,lo,hi,val,step):
        c=QDoubleSpinBox();c.setDecimals(2 if step<1 else 0);c.setRange(lo,hi);c.setValue(val);c.setSingleStep(step);c.setKeyboardTracking(False);c.valueChanged.connect(self.changed);return c

    def add_num(self,l,r,label,key,lo,hi,val,step,col=0):
        c=self.spin(lo,hi,val,step);self.controls[key]=c
        l.addWidget(QLabel(label),r,col);l.addWidget(c,r,col+1)

    def check(self,label,key,value):
        c=QCheckBox(label);c.setChecked(value);self.controls[key]=c;c.toggled.connect(self.changed);return c

    def add_choice(self,l,r,label,key,choices):
        c=QComboBox();c.addItems(choices);self.controls[key]=c;c.currentTextChanged.connect(self.changed)
        l.addWidget(QLabel(label),r,0);l.addWidget(c,r,1)

    def settings(self):
        data={}
        for key,c in self.controls.items():
            data[key]=c.isChecked() if isinstance(c,QCheckBox) else c.currentText() if isinstance(c,QComboBox) else c.value()
        data["hum"]=int(data["hum"]);data["eq"]=tuple(c.value() for c in self.eq);data["parametric"]=tuple(tuple(c.value() for c in line) for line in self.param)
        return M.Settings(**data)

    def refresh_mode(self):
        self.controls["gain"].setEnabled(self.controls["mode"].currentText()=="Manual")
        self.controls["target"].setEnabled(self.controls["mode"].currentText()=="Loudness")

    def changed(self,*args):
        if self.loading or not hasattr(self,"last"):return
        s=self.settings()
        if s==self.last:return
        self.history.append(self.last);self.history=self.history[-100:];self.redo_stack.clear();self.last=s
        self.loading=True;self.preset.setCurrentText("Custom");self.loading=False
        self.invalidate();self.refresh_mode()

    def set_settings(self,s,record=False):
        M.validate(s)
        if record and s!=self.last:self.history.append(self.last);self.redo_stack.clear()
        self.loading=True
        data=asdict(s)
        for key,c in self.controls.items():
            value=data[key]
            if isinstance(c,QCheckBox):c.setChecked(value)
            elif isinstance(c,QComboBox):c.setCurrentText(str(value))
            else:c.setValue(value)
        for c,v in zip(self.eq,s.eq):c.setValue(v)
        for line,values in zip(self.param,s.parametric):
            for c,v in zip(line,values):c.setValue(v)
        self.preset.setCurrentText(next((n for n,v in M.PRESETS.items() if v==s),"Custom"))
        self.loading=False;self.last=self.settings();self.invalidate();self.refresh_mode()

    def apply_preset(self,name):
        if not self.loading and name in M.PRESETS:self.set_settings(M.PRESETS[name],True)

    def flat(self):
        from dataclasses import replace
        self.set_settings(replace(self.settings(),eq=(0,)*10,parametric=M.Settings().parametric),True)

    def undo(self):
        if self.history:
            self.redo_stack.append(self.settings());self.set_settings(self.history.pop())

    def redo(self):
        if self.redo_stack:
            self.history.append(self.settings());self.set_settings(self.redo_stack.pop())

    def save_preset(self):
        self.owner.prefs.setValue("mastering_custom",json.dumps(asdict(self.settings())))
        self.note.setText("Custom preset saved locally.")

    def load_preset(self):
        raw=self.owner.prefs.value("mastering_custom","")
        if not raw:raise ValueError("No saved custom preset.")
        d=json.loads(raw);d["eq"]=tuple(d["eq"]);d["parametric"]=tuple(map(tuple,d["parametric"]))
        self.set_settings(M.Settings(**d),True)

    def meters(self,name,s=None):
        vals=[fmt(s.lufs,"LUFS"),fmt(s.true_peak,"dBTP"),fmt(s.peak,"dBFS"),fmt(s.rms,"dBFS"),fmt(s.lra,"LU"),fmt(s.crest,"dB")] if s else ["—"]*6
        for lab,v in zip(self.values[name],vals):lab.setText(v)

    def invalidate(self):
        self.meters("Master");self.note.setText("Settings changed • render or preview to measure the new master.")
        self.display.after=None;self.display.update()

    def clean(self):
        if self.cache:self.cache.cleanup()
        self.cache=None;self.result=None;self.rendered_settings=None

    def available(self):
        if self.owner.busy:raise ValueError("Wait for the current job to finish.")

    def require(self):
        self.available()
        if not self.path:raise ValueError("Open a recording first.")

    def open(self):
        self.available()
        filename=QFileDialog.getOpenFileName(self,"Open recording",str(Path.home()),"Audio ("+" ".join("*"+f for f in M.FORMATS)+")")[0]
        if filename:
            self.owner.stop();self.clean()
            self.path=Path(filename);self.info=None;self.stats=None
            self.file.setText(str(self.path));self.start.setRange(0,0);self.meta.setText("Analyzing recording…")
            self.meters("Original");self.invalidate();self.display.set_audio(None)
            self.analyze()

    def analyze(self):
        self.require();path=self.path
        def work():
            info=M.probe(path);return info,M.analyze(path),M.excerpt(path,0,min(15,info.duration))
        def done(r):
            self.info,self.stats,a=r
            self.start.setRange(0,max(0,self.info.duration-.1))
            self.meta.setText(f"{self.info.duration/60:.2f} min  •  {self.info.rate:,} Hz  •  {self.info.channels} channel(s)")
            self.meters("Original",self.stats); self.display.set_audio(a)
            self.note.setText("Ready to render • original unchanged.")
        self.owner.job("Mastering: measuring original…",work,done)

    def valid_cache(self,s):
        return self.result is not None and self.rendered_settings==s and self.result.path.exists()

    def get_render(self,s,then):
        self.require()
        if self.valid_cache(s):then(self.result);return
        self.owner.stop();self.clean();path=self.path
        def work():
            tmp=tempfile.TemporaryDirectory(prefix="stem-master-")
            try:r=M.master(path,Path(tmp.name),s,self.stats);return tmp,r
            except Exception:tmp.cleanup();raise
        def done(pair):
            self.cache,self.result=pair;self.rendered_settings=s;self.stats=self.result.before
            self.meters("Original",self.stats)
            if self.settings()==s:
                self.meters("Master",self.result.after);self.note.setText(f"{self.result.gain:+.1f} dB gain before safety processing • {self.result.note}")
            then(self.result)
        self.owner.job("Mastering: rendering and verifying true peak…",work,done)

    def render_only(self):
        self.get_render(self.settings(),lambda r:None)

    def preview(self,master):
        self.require();s=self.settings();start=self.start.value();match=self.match.isChecked();path=self.path
        def play(r=None):
            pos=max(0,start-(r.start if r else 0))
            if r and pos>=r.duration:raise ValueError("Preview start is beyond the trimmed master.")
            original_start=max(start,r.start) if r else start
            def work():
                a=M.excerpt(path,original_start)
                b=M.excerpt(r.path,pos) if r else None
                if match and b is not None:
                    # True level-match for selected excerpt using RMS, attenuation only.
                    n=min(len(a),len(b));av=float(np.sqrt(np.mean(a[:n]**2)));bv=float(np.sqrt(np.mean(b[:n]**2)))
                    if av>1e-9 and bv>1e-9:
                        if av>bv:a*=bv/av
                        else:b*=av/bv
                return a,b
            def done(pair):
                a,b=pair;self.display.set_audio(a,b)
                if self.owner.nav.currentItem().text()=="Mastering Studio":
                    self.owner.listen(b if master else a)
                    self.owner.status.setText(("Master" if master else "Original")+" • up to 30 s preview"+(" • RMS matched" if match and b is not None else ""))
            self.owner.job("Preparing audio preview…",work,done)
        if master or match:self.get_render(s,play)
        else:play()

    def export(self):
        self.require();s=self.settings();ext="."+self.format.currentText().lower()
        default=M.next_name(self.path.parent,self.path.stem,ext)
        f=QFileDialog.getSaveFileName(self,"Save mastered copy",str(default),self.format.currentText()+" (*"+ext+")")[0]
        if not f:return
        out=Path(f)
        if not out.suffix:out=out.with_suffix(ext)
        if out.exists() or out.resolve()==self.path.resolve():raise ValueError("Choose a new filename; originals are protected.")
        def after(r):
            def done(stats):
                self.meters("Master",stats);self.note.setText(f"Saved {out.name} • measured encoded output • {fmt(stats.lufs,'LUFS')}, {fmt(stats.true_peak,'dBTP')}")
            self.owner.job("Encoding and checking final file…",lambda:M.save(r,out,s.ceiling),done)
        self.get_render(s,after)

    def batch(self):
        self.available()
        files=QFileDialog.getOpenFileNames(self,"Choose recordings",str(Path.home()),"Audio ("+" ".join("*"+f for f in M.FORMATS)+")")[0]
        if not files:return
        folder=QFileDialog.getExistingDirectory(self,"Choose output folder")
        if not folder:return
        s=self.settings();ext="."+self.format.currentText().lower()
        self.batch_cancel.clear();self.cancel_btn.setEnabled(True)
        def work():
            rows=[]
            for i,p in enumerate(files):
                if self.batch_cancel.is_set():break
                self.owner.jobs.put(("master_progress",f"Mastering {i+1}/{len(files)} • {Path(p).name}"))
                try:
                    with tempfile.TemporaryDirectory(prefix="stem-master-") as d:
                        r=M.master(p,Path(d),s)
                        out=M.next_name(folder,Path(p).stem,ext);a=M.save(r,out,s.ceiling)
                        rows.append(f"Saved {out.name} | {fmt(a.lufs,'LUFS')} | {fmt(a.true_peak,'dBTP')}")
                except Exception as e:rows.append(f"FAILED {Path(p).name}: {e}")
            return rows
        def done(rows):
            self.cancel_btn.setEnabled(False)
            self.note.setText(f"Batch complete • {sum(x.startswith('Saved ') for x in rows)} saved of {len(files)} selected.")
            msg=QMessageBox(self);msg.setWindowTitle("Batch results");msg.setText(self.note.text());msg.setDetailedText("\n".join(rows));msg.exec()
        self.owner.job("Mastering batch…",work,done)
