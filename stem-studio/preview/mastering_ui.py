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
from mastering_playback import Player
from mastering_graphs import ProcessorGraph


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
    def __init__(self,owner,wave_class):
        super().__init__()
        self.owner=owner
        self.player=Player(); self.sample_levels=(1.,1.); self.sample=None; self.sample_cache=None; self.sample_key=None; self.source_mode='Original'; self.selection=None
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
        self.wave=wave_class(); self.wave.seek.connect(self.seek); self.wave.select.connect(self.select_range)
        layout.addWidget(self.wave,1)
        self.start=QDoubleSpinBox();self.start.setDecimals(1);self.start.setRange(0,0);self.start.setSingleStep(10);self.start.setSuffix(" s")
        self.start.valueChanged.connect(self.seek)
        self.length=QComboBox();self.length.addItems(["10 s","30 s","1 min","5 min","Selection"]);self.length.setCurrentIndex(1)
        self.match=QCheckBox("Level-matched A/B")
        self.loop=QCheckBox("Loop")
        self.position=QLabel("0:00 / 0:00")
        layout.addWidget(row(self.position,None,self.btn("−10s",lambda:self.seek(self.wave.pos-10)),self.btn("+10s",lambda:self.seek(self.wave.pos+10)),self.btn("Zoom −",lambda:self.zoom(.5)),self.btn("Zoom +",lambda:self.zoom(2)),self.btn("Fit",lambda:self.zoom(0))))
        layout.addWidget(row("Position",self.start,"Sample",self.length,self.loop,self.match,None,self.btn("Play / pause",self.toggle),self.btn("Stop",owner.stop)))
        layout.addWidget(row(self.btn("A Original",lambda:self.preview(False)),self.btn("B Quick preview",lambda:self.preview(True),True),self.btn("New sample",self.new_sample),self.btn("Play full master",self.play_full),None))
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
        param=QWidget();pl=QVBoxLayout(param)
        self.eq_graph=ProcessorGraph(self,"eq");pl.addWidget(self.eq_graph)
        pl.addWidget(row(self.check("EQ enabled","eq_enabled",True),None,self.btn("Reset EQ",self.flat)))
        pg=QGridLayout();pl.addLayout(pg);self.types=[]
        # Two groups of four bands, so all eight remain visible.
        for group in range(2):
            for j,txt in enumerate(("Band","Type","Hz","dB","Q")):pg.addWidget(QLabel(txt),0,group*5+j)
        for i,(f,g,q) in enumerate(M.Settings().parametric):
            r=i%4+1;col=(i//4)*5
            pg.addWidget(QLabel(str(i+1)),r,col)
            c=QComboBox();c.addItems(M.FILTER_TYPES);c.currentTextChanged.connect(self.changed);self.types.append(c);pg.addWidget(c,r,col+1)
            widgets=[]
            for j,(lo,hi,value,step) in enumerate(((20,20000,f,10),(-12,12,g,.5),(.2,12,q,.1)),2):
                c=self.spin(lo,hi,value,step);pg.addWidget(c,r,col+j);widgets.append(c)
            self.param.append(widgets)
        tabs.addTab(param,"Parametric EQ")
        dynamics=QWidget();dl=QVBoxLayout(dynamics)
        self.comp_graph=ProcessorGraph(self,"compressor");dl.addWidget(self.comp_graph)
        dg=QGridLayout();dl.addLayout(dg)
        dg.addWidget(self.check("Compressor enabled","compressor",False),0,0,1,2)
        dg.addWidget(self.check("Auto makeup","auto_makeup",False),0,2,1,2)
        for i,(label,key,lo,hi,val,step) in enumerate([
            ("Threshold (dB)","threshold",-60,0,-18,1),("Ratio","ratio",1,10,2,.1),
            ("Attack (ms)","attack",1,200,20,1),("Release (ms)","release",10,2000,150,10)],1):
            self.add_num(dg,i,label,key,lo,hi,val,step)
        self.add_num(dg,1,"Knee (dB)","knee",0,18,3,.5,2)
        self.add_num(dg,2,"Makeup (dB)","makeup",0,24,0,.5,2)
        self.add_num(dg,3,"Bass boost (dB)","bass",-12,12,0,.5,2)
        self.add_num(dg,4,"Stereo width (%)","width",0,200,100,5,2)
        self.add_num(dg,5,"Balance (L/R %)","balance",-100,100,0,5,2)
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
        self.format=QComboBox();self.format.addItems(["WAV","MP3","FLAC","M4A"])
        self.cancel_btn=self.btn("Stop after current file",self.batch_cancel.set);self.cancel_btn.setEnabled(False)
        layout.addWidget(row(self.btn("Render full master",self.render_only),None,"Export",self.format,self.btn("Save mastered copy",self.export,True),self.btn("Batch master",self.batch),self.cancel_btn))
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
        data["filter_types"]=tuple(c.currentText() for c in self.types)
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
        for c,v in zip(self.types,s.filter_types):c.setCurrentText(v)
        for line,values in zip(self.param,(*s.parametric,*M.Settings().parametric[len(s.parametric):])):
            for c,v in zip(line,values):c.setValue(v)
        self.preset.setCurrentText(next((n for n,v in M.PRESETS.items() if v==s),"Custom"))
        self.loading=False;self.last=self.settings();self.invalidate();self.refresh_mode()

    def apply_preset(self,name):
        if not self.loading and name in M.PRESETS:self.set_settings(M.PRESETS[name],True)

    def flat(self):
        from dataclasses import replace
        self.set_settings(replace(self.settings(),eq=(0,)*10,parametric=M.Settings().parametric,filter_types=M.Settings().filter_types),True)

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
        d=json.loads(raw);d["eq"]=tuple(d["eq"]);d["parametric"]=tuple(map(tuple,d["parametric"]));d["filter_types"]=tuple(d.get("filter_types",M.Settings().filter_types))
        self.set_settings(M.Settings(**d),True)

    def meters(self,name,s=None):
        vals=[fmt(s.lufs,"LUFS"),fmt(s.true_peak,"dBTP"),fmt(s.peak,"dBFS"),fmt(s.rms,"dBFS"),fmt(s.lra,"LU"),fmt(s.crest,"dB")] if s else ["—"]*6
        for lab,v in zip(self.values[name],vals):lab.setText(v)

    def invalidate(self):
        if self.source_mode!="Original":self.stop_playback();self.source_mode="Original"
        self.meters("Master");self.note.setText("Settings changed • render or preview to measure the new master.")
        self.display.after=None;self.display.update();self.eq_graph.update();self.comp_graph.update()

    def clean(self):
        if self.cache:self.cache.cleanup()
        self.cache=None;self.result=None;self.rendered_settings=None
        self.clear_sample()

    def available(self):
        if self.owner.busy:raise ValueError("Wait for the current job to finish.")

    def require(self):
        self.available()
        if not self.path:raise ValueError("Open a recording first.")

    def open(self):
        self.available()
        filename=QFileDialog.getOpenFileName(self,"Open recording",str(Path.home()),"Audio ("+" ".join("*"+f for f in M.FORMATS)+")")[0]
        if filename:self.load_path(filename)

    def load_path(self,filename):
        self.available()
        self.owner.stop();self.clean()
        self.path=Path(filename);self.info=None;self.stats=None
        self.file.setText(str(self.path));self.start.setRange(0,0);self.meta.setText("Analyzing recording…")
        self.meters("Original");self.invalidate();self.display.set_audio(None)
        self.analyze()

    def analyze(self):
        self.require();path=self.path
        def work():
            info=M.probe(path);return info,M.analyze(path),M.excerpt(path,0,min(15,info.duration)),M.envelope(path,info)
        def done(r):
            self.info,self.stats,a,(peaks,stride)=r
            self.wave.data=[(peaks,stride)];self.wave.length=self.info.duration;self.wave.cache_key=None;self.wave.offset=self.wave.pos=self.wave.start=self.wave.end=0.;self.wave.zoom=1;self.selection=None;self.wave.update()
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

    def clear_sample(self):
        self.player.stop()
        if self.sample_cache:self.sample_cache.cleanup()
        self.sample=self.sample_cache=self.sample_key=None

    def stop_playback(self):
        self.player.stop();self.player.ended=False

    def seek(self,position):
        if not self.info:return
        pos=max(0,min(float(position),self.info.duration-.001))
        playing=self.player.playing
        self.wave.pos=pos
        if not self.wave.offset<=pos<self.wave.offset+self.wave.length/self.wave.zoom:
            self.wave.offset=max(0,min(pos-self.wave.length/self.wave.zoom/2,self.wave.length-self.wave.length/self.wave.zoom))
        self.start.blockSignals(True);self.start.setValue(pos);self.start.blockSignals(False)
        self.wave.update();self.update_position(pos)
        if playing:
            self.guard(lambda:self.play_at(self.source_mode,pos))

    def update_position(self,pos):
        def clock(v):
            sec=int(max(0,v));return f"{sec//3600}:{sec//60%60:02d}:{sec%60:02d}"
        self.position.setText(f"{clock(pos)} / {clock(self.info.duration)}")

    def select_range(self,a,b):
        self.selection=(a,b);self.length.setCurrentText("Selection");self.seek(a)

    def zoom(self,factor):
        w=self.wave
        w.zoom=max(1,min(256,w.zoom*factor)) if factor else 1
        w.offset=max(0,min(w.pos-w.length/w.zoom/2,w.length-w.length/w.zoom));w.update()

    def bounds(self):
        start=self.wave.pos
        if self.length.currentText()=="Selection" and self.selection:
            start,end=self.selection
            return start,min(300,end-start)
        return start,[10,30,60,300,30][self.length.currentIndex()]

    def play_at(self,mode,pos):
        self.require()
        if not self.info:raise ValueError("Wait for analysis.")
        offset=0.;end=self.info.duration;path=self.path;gain=1.
        r=self.sample if mode=="Preview" else self.result if mode=="Full master" else None
        if mode!="Original":
            if not r:raise ValueError("Render this version first.")
            offset=r.start;end=offset+r.duration;path=r.path
            if not offset<=pos<end:raise ValueError("Position is outside the rendered audio. Select a new preview.")
        looprange=(self.selection if self.loop.isChecked() and self.selection else None)
        if mode=="Original" and self.match.isChecked() and self.sample and self.sample.start<=pos<self.sample.start+self.sample.duration:
            end=self.sample.start+self.sample.duration
        if looprange and looprange[0]<=pos<looprange[1]:end=min(end,looprange[1])
        if self.match.isChecked() and self.sample and self.sample_key and self.sample_key[0]==self.settings() and self.sample.start<=pos<self.sample.start+self.sample.duration:
            av,bv=self.sample_levels
            if av>1e-9 and bv>1e-9:
                gain=min(1,bv/av) if mode=="Original" else min(1,av/bv) if mode=="Preview" else 1
        self.owner.stop();self.source_mode=mode
        self.play_origin=offset;self.loop_origin=pos;self.play_end=end
        self.player.play(path,pos-offset,end-offset,self.owner.monitor.device,gain)
        self.owner.status.setText(f"{mode} • playing")

    def tick(self):
        if self.player.error:
            self.owner.status.setText(self.player.error);self.player.error=""
        if self.player.playing or self.player.ended:
            pos=self.player.position+self.play_origin;self.wave.pos=pos
            self.start.blockSignals(True);self.start.setValue(pos);self.start.blockSignals(False)
            if not self.wave.offset<=pos<self.wave.offset+self.wave.length/self.wave.zoom:
                self.wave.offset=max(0,min(pos,self.wave.length-self.wave.length/self.wave.zoom))
            self.wave.update();self.update_position(pos)
            if self.player.ended:
                self.player.ended=False
                if self.loop.isChecked():self.guard(lambda:self.play_at(self.source_mode,self.loop_origin))
                else:self.player.stop();self.owner.status.setText("Playback complete")

    def toggle(self):
        if self.player.playing:self.player.stop()
        else:self.play_at(self.source_mode,self.wave.pos)

    def play_full(self):
        if not self.valid_cache(self.settings()):raise ValueError("Use Render full master first.")
        self.play_at("Full master",max(self.wave.pos,self.result.start))

    def new_sample(self):
        self.clear_sample();self.preview(True)

    def preview(self,master):
        self.require()
        if not self.info:raise ValueError("Wait for analysis.")
        if not master:
            self.play_at("Original",self.wave.pos);return
        s=self.settings();start,duration=self.bounds();path=self.path
        key=(s,start,duration)
        if self.sample and self.sample_key and self.sample_key[0]==s and self.sample.start<=self.wave.pos<self.sample.start+self.sample.duration:
            self.play_at("Preview",self.wave.pos);return
        self.owner.stop();self.clear_sample()
        def work():
            tmp=tempfile.TemporaryDirectory(prefix="stem-sample-")
            try:
                r=M.quick_preview(path,Path(tmp.name),s,self.stats,start,duration,self.info)
                a=M.excerpt(path,start,min(15,r.duration));b=M.excerpt(r.path,0,min(15,r.duration))
                return tmp,r,a,b
            except Exception:tmp.cleanup();raise
        def done(pair):
            self.sample_cache,self.sample,a,b=pair;self.sample_key=key
            self.sample_levels=(float(np.sqrt(np.mean(a**2))),float(np.sqrt(np.mean(b**2))))
            self.display.set_audio(a,b)
            self.note.setText(f"Sample only • {self.sample.duration:.1f}s • {self.sample.gain:+.1f} dB estimated gain • {self.sample.note}")
            if self.owner.nav.currentItem().text()=="Mastering Studio":
                self.play_at("Preview",start)
        self.owner.job("Rendering selected sample only…",work,done)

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
