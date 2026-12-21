import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from pathlib import Path
import threading,queue,subprocess,sys,tempfile,json,sqlite3,shutil,os,copy
import time,re
import traceback,ctypes
# Installed app keeps runtime and FFmpeg private to this process.
BIN=Path(__file__).resolve().parent.parent/'ffmpeg'/'bin'
if BIN.is_dir(): os.environ['PATH']=str(BIN)+os.pathsep+os.environ.get('PATH','')
if os.name=='nt': ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('GilbertCollective.StemStudio')
import batch as B
from live_mix import LiveMix
import numpy as np
import engine as E

BG='#101820'; PANEL='#19252e'; GREEN='#38ce89'; FG='#edf4f0'; MUTED='#9caeb9'
ROOT=Path.home()/ 'StemStudio'; ROOT.mkdir(exist_ok=True)
FORMATS=[('Audio','*.wav *.mp3 *.flac *.m4a *.aac *.aif *.aiff *.ogg *.opus *.wma'),('All files','*.*')]
class App(tk.Tk):
 def __init__(self):
    super().__init__(); self.title('Stem Studio | The Gilbert Collective — Preview 5.2 Classic'); self.geometry('1260x800'); self.minsize(900,600); self.configure(bg=BG)
    st=ttk.Style(self); st.theme_use('clam'); st.configure('.',background=BG,foreground=FG,fieldbackground=PANEL,font=('Segoe UI',10)); st.configure('TButton',background=PANEL,padding=7); st.map('TButton',background=[('active','#275041')]); st.configure('Treeview',background=PANEL,fieldbackground=PANEL,foreground=FG,rowheight=28); st.map('Treeview',background=[('selected','#205641')]); st.configure('TEntry',fieldbackground=PANEL,foreground=FG); st.configure('TCombobox',fieldbackground=PANEL,foreground=FG,background=PANEL,arrowcolor=FG); st.map('TCombobox',fieldbackground=[('readonly',PANEL)],foreground=[('readonly',FG)],selectbackground=[('readonly',PANEL)],selectforeground=[('readonly',FG)]); self.option_add('*TCombobox*Listbox.background',PANEL); self.option_add('*TCombobox*Listbox.foreground',FG); self.option_add('*TCombobox*Listbox.selectBackground','#205641'); self.option_add('*TCombobox*Listbox.selectForeground',FG); st.configure('TCheckbutton',background=BG); st.configure('Accent.TLabel',foreground=GREEN,font=('Segoe UI',16,'bold'))
    self.cancel_event=threading.Event(); self.job_started=0; self.job_stage=""; self.dance_pos=0.; self.dance_state="Stopped"; self.dance_token=0; self.dance_file=None; self.dance_proc=None; self.wave_cache=None; self.q=queue.Queue(); self.busy=False; self.process=None; self.player=None; self.raw_restore=None; self.restored=None; self.tracks=[]; self.buses={x:E.defaults() for x in ['Drums','Instruments','Vocals']}; self.master_fx=E.defaults(); self.audio=None; self.sr=44100; self.beats=[]; self.undo=[]; self.selection=None; self.det=[]; self.source=None; self.project=None
    self.db=sqlite3.connect(ROOT/'catalog.sqlite'); self.db.execute('create table if not exists labels(path text primary key,label text,evidence text)'); self.db.commit()
    head=ttk.Frame(self,padding=14); head.pack(fill='x'); ttk.Label(head,text='STEM STUDIO',style='Accent.TLabel').pack(side='left'); ttk.Label(head,text='   THE GILBERT COLLECTIVE  /  PREVIEW 5.1',foreground=MUTED).pack(side='left')
    self.status=tk.StringVar(value='Ready • Original files are never overwritten'); ttk.Label(self,textvariable=self.status,padding=9).pack(side='bottom',fill='x'); st.configure('Job.Horizontal.TProgressbar',background=GREEN,troughcolor=PANEL); self.bar=ttk.Progressbar(self,mode='indeterminate',style='Job.Horizontal.TProgressbar'); self.bar.pack(side='bottom',fill='x')
    body=ttk.Frame(self); body.pack(fill='both',expand=True); nav=ttk.Frame(body,padding=10); nav.pack(side='left',fill='y'); self.main=ttk.Frame(body,padding=12); self.main.pack(side='left',fill='both',expand=True); self.pages={}
    for title,build in [('Studio Mixer',self.mixer),('Dance Editor',self.editor),('AI Separation',self.separator),('Live Set Editor',self.live_sets),('Restoration',self.restoration),('Stem Detective',self.detective),('Music Library',self.library),('Setup & About',self.about)]:
        page=ttk.Frame(self.main); self.pages[title]=page; ttk.Button(nav,text=title,command=lambda t=title:self.show(t),width=19).pack(fill='x',pady=4); build(page)
    ttk.Button(nav,text='Check for updates',command=lambda:__import__('studio_updates').show(self),width=19).pack(side='bottom',fill='x',pady=8)
    icon=Path(__file__).resolve().parent/'StemStudio.ico'
    if os.name=='nt' and icon.is_file(): self.iconbitmap(str(icon))
    self.live_mix=LiveMix();self.mix_wave_cache=[];self.draw_console();self.show('Studio Mixer'); self.after(100,self.poll); self.protocol('WM_DELETE_WINDOW',self.close)
 def show(self,title):
    for p in self.pages.values():p.pack_forget()
    self.pages[title].pack(fill='both',expand=True)
 def heading(self,p,t,sub):
    ttk.Label(p,text=t,style='Accent.TLabel').pack(anchor='w'); ttk.Label(p,text=sub,foreground=MUTED,wraplength=830).pack(anchor='w',pady=(3,12))
 def buttons(self,p,items):
    r=ttk.Frame(p);r.pack(fill='x',pady=5)
    for name,fn in items:ttk.Button(r,text=name,command=fn).pack(side='left',padx=(0,5))
    return r
 def job(self,label,fn,done=lambda x:None):
    if self.busy: messagebox.showinfo('Busy','A job is running.');return
    self.busy=True; self.job_started=time.monotonic(); self.job_stage=label; self.status.set(label);self.bar.start(12); self.dance_bar.start(12); self.job_text.set(label)
    def worker():
        try:self.q.put(('done',fn(),done))
        except Exception as ex:self.q.put(('error',str(ex),None))
    threading.Thread(target=worker,daemon=True).start()
 def poll(self):
    if getattr(self,'_closing',False):return
    try:
        while True:
            kind,value,callback=self.q.get_nowait()
            if kind=='log':self.log.insert('end',value);self.log.see('end');continue
            if kind=='stage':self.job_stage=value;continue
            if kind=='progress':
                i,n,p,label=value;self.sep_progress.configure(value=p);self.batch_progress.configure(value=100*(i+(p==100))/n);self.sep_status.set(f'{i+1}/{n} • {label} • recording {p:.0f}%');continue
            if kind=='dance_clock':
                token,pos=value
                if token==self.dance_token and self.dance_state=='Playing':self.dance_pos=max(self.dance_pos,min(self.duration(),pos));self.draw_playhead()
                continue
            if kind=='dance_end':
                token,rc,detail=value
                if token==self.dance_token and self.dance_state=='Playing':
                    self.dance_proc=None;self.dance_state='Ended' if rc==0 else 'Stopped'
                    if rc==0:self.dance_pos=self.duration()
                    self.draw_playhead()
                    if rc:messagebox.showerror('Playback',detail or f'FFplay exited {rc}')
                continue
            self.busy=False;self.bar.stop();self.dance_bar.stop();self.job_text.set(("Failed" if kind=="error" else "Complete")+f" • {time.monotonic()-self.job_started:.1f} sec")
            if kind=='error':self.status.set('Job failed');messagebox.showerror('Stem Studio',value)
            else:
                self.status.set('Ready • Original files preserved')
                try:callback(value)
                except Exception as ex:messagebox.showerror('Stem Studio',str(ex))
                if getattr(self,'_closing',False):return
    except queue.Empty:pass
    if self.busy:
        msg=f'{self.job_stage}  •  {time.monotonic()-self.job_started:.1f} sec elapsed'
        self.status.set(msg);self.job_text.set(msg)
    self.update_mix_transport();self.after(100,self.poll)
 def play(self,a):
    try:
        self.stop(); fd,name=tempfile.mkstemp(prefix='stem_preview_',suffix='.wav',dir=ROOT);os.close(fd);path=Path(name);self.preview_path=path; E.sf.write(path,np.clip(a,-1,1),44100,subtype='PCM_16'); self.player=subprocess.Popen([E.exe('ffplay'),'-nodisp','-autoexit','-loglevel','error',str(path)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=B.FLAGS)
    except Exception as e:messagebox.showerror('Playback',str(e))
 def stop(self):
    if hasattr(self,"live_mix"):self.live_mix.stop()
    self.stop_dance()
    if self.player and self.player.poll() is None:self.player.terminate();self.player.wait(timeout=5)
    self.player=None
    if hasattr(self,'preview_path'):
        try:self.preview_path.unlink(missing_ok=True)
        except OSError:pass
 def close(self):
    if self.busy and not messagebox.askyesno('Exit','A job is running. Exit anyway?'):return
    self._closing=True
    self.cancel_event.set();self.stop();self.invalidate_dance()
    if self.process and self.process.poll() is None:self.process.terminate()
    self.db.close();self.destroy()
 def mixer(self,p):
    ttk.Label(p,text='Multitrack Mixer',style='Accent.TLabel').pack(anchor='w');ttk.Label(p,text='Live monitor: gain, pan, mute and solo • Render FX mix for EQ, gate and compression',foreground=MUTED).pack(anchor='w')
    ttk.Style(self).configure('Mixer.TButton',padding=(4,3))
    def compact(items):
        r=ttk.Frame(p);r.pack(fill='x',pady=2)
        for name,fn in items:ttk.Button(r,text=name,command=fn,style='Mixer.TButton').pack(side='left',padx=(0,3))
        return r
    compact([('Import tracks',self.import_tracks),('Remove',self.remove_track),('Save session',self.save_session),('Open session',self.open_session),('Render FX mix',self.preview_mix)])
    compact([('Export mix',self.export_mix),('Aligned WAVs',self.export_tracks),('Master bus',lambda:self.edit_strip(self.master_fx,'Master')),('Drum bus',lambda:self.edit_strip(self.buses['Drums'],'Drums')),('Inst. bus',lambda:self.edit_strip(self.buses['Instruments'],'Instruments')),('Vocal bus',lambda:self.edit_strip(self.buses['Vocals'],'Vocals'))])
    self.mt=ttk.Treeview(p,columns=('name','bus','db','pan','eq','gate','comp','mute','solo','peak'),show='headings',selectmode='browse'); widths=[230,100,65,55,60,55,60,55,55,90]
    for col,w in zip(self.mt['columns'],widths):self.mt.heading(col,text=col.upper());self.mt.column(col,width=w,stretch=col=='name')
    r=compact([('Play / Resume',self.play_live_mix),('Pause',lambda:self.live_mix.pause()),('Stop',self.stop),('-10 sec',lambda:self.seek_mix(-10,True)),('+10 sec',lambda:self.seek_mix(10,True))]);self.mix_clock=tk.StringVar(value='00:00.0 / 00:00.0');ttk.Label(r,textvariable=self.mix_clock,foreground=GREEN).pack(side='right')
    self.mix_wave=tk.Canvas(p,bg=PANEL,height=76,highlightthickness=0);self.mix_wave.pack(fill='x',pady=2);self.mix_wave.bind('<Configure>',lambda e:self.draw_mix_wave());self.mix_wave.bind('<Button-1>',lambda e:self.seek_mix(e.x/max(1,self.mix_wave.winfo_width())*self.live_mix.length/self.live_mix.rate))
    frame=ttk.Frame(p);frame.pack(fill='both',expand=True,pady=3);frame.rowconfigure(0,weight=1);frame.columnconfigure(0,weight=1)
    self.console_canvas=tk.Canvas(frame,bg=BG,height=240,highlightthickness=0);self.console_canvas.grid(row=0,column=0,sticky='nsew');self.console_scroll=ttk.Scrollbar(frame,orient='horizontal',command=self.console_canvas.xview);self.console_scroll.grid(row=1,column=0,sticky='ew');ys=ttk.Scrollbar(frame,orient='vertical',command=self.console_canvas.yview);ys.grid(row=0,column=1,sticky='ns');self.console_canvas.configure(xscrollcommand=self.console_scroll.set,yscrollcommand=ys.set);self.console=ttk.Frame(self.console_canvas);self.console_canvas.create_window((0,0),window=self.console,anchor='nw'); self.console.bind('<Configure>',lambda e:self.console_canvas.configure(scrollregion=self.console_canvas.bbox('all')));self.console_selection=None;self.console_vars=[];self.meter=tk.StringVar(value='Master peak: —');ttk.Label(p,textvariable=self.meter,foreground=GREEN).pack(anchor='w')
 def sync_live_mix(self):
    if hasattr(self,'live_mix'):self.live_mix.configure(self.tracks,self.buses,self.master_fx)
 def play_live_mix(self):
    if not self.tracks:return
    try:
        self.stop_dance()
        if self.player and self.player.poll() is None:self.player.terminate();self.player.wait(timeout=2)
        self.player=None;self.sync_live_mix();self.live_mix.play()
    except Exception as e:messagebox.showerror('Live playback',f'{e}\nLive monitoring requires sounddevice and a working audio output.')
 def seek_mix(self,t,relative=False):
    if relative:t+=self.live_mix.pos/self.live_mix.rate
    self.live_mix.seek(t);self.update_mix_transport()
 def build_mix_wave(self):
    self.mix_wave_cache=[]
    length=max((len(t['audio']) for t in self.tracks),default=0)
    if not length:return
    # Peak envelope with aligned time axes. At most 900 bins per track.
    for t in self.tracks:
        a=t['audio']; step=max(1,(length+899)//900); peaks=np.maximum.reduceat(np.max(np.abs(a),axis=1),np.arange(0,len(a),step)) if len(a) else np.array([])
        self.mix_wave_cache.append((t['name'],peaks,step,length))
 def draw_mix_wave(self):
    c=self.mix_wave;c.delete('all');w=max(1,c.winfo_width());h=max(1,c.winfo_height());n=len(getattr(self,'mix_wave_cache',[]))
    if not n:c.create_text(12,h/2,text='Import stems to view aligned waveforms',anchor='w',fill=MUTED);return
    for i,(name,peaks,step,length) in enumerate(self.mix_wave_cache):
        y=(i+.5)*h/n;scale=max(1,h/n*.40);color=['#38ce89','#569add','#d5a356','#a78cdb'][i%4]
        for j,v in enumerate(peaks):
            x=j*step/length*w;v=min(1,float(v))*scale;c.create_line(x,y-v,x,y+v,fill=color)
        c.create_text(5,y,text=name[:20],anchor='w',fill=FG,font=('Segoe UI',8));c.create_line(0,(i+1)*h/n,w,(i+1)*h/n,fill=BG)
    self.update_mix_transport()
 def update_mix_transport(self):
    if not hasattr(self,'live_mix'):return
    m=self.live_mix;c=self.mix_wave;c.delete('playhead')
    if m.length:
        x=min(c.winfo_width()-1,m.pos/m.length*c.winfo_width());c.create_line(x,0,x,c.winfo_height(),fill='white',width=2,tags='playhead')
    self.mix_clock.set(f'{self.stamp(m.pos/m.rate)} / {self.stamp(m.length/m.rate)}'+(' • Playing' if m.playing else ''))
    if m.playing:
        self.meter.set(f'Master monitor peak: {m.master_peak:.1f} dBFS'+(' • CLIP' if m.master_peak>0 else ''))
        for i,v in getattr(self,'live_peak_vars',{}).items():v.set(f'{m.peaks.get(i,-180):.1f} dBFS' if i in m.peaks else '—')
 def refresh_mix(self):
    self.mt.delete(*self.mt.get_children())
    for i,t in enumerate(self.tracks):self.mt.insert('', 'end',iid=str(i),values=(t['name'],t['bus'],f"{t['db']:+.1f}",f"{t['pan']:+.2f}",'On' if any(t[k] for k in ['hp','low','mid','high']) else 'Off','On' if t['gate'] else 'Off','On' if t['comp'] else 'Off','Yes' if t['mute'] else '', 'Yes' if t['solo'] else '',t.get('peak','—')))
    self.sync_live_mix();self.build_mix_wave();self.draw_mix_wave();self.draw_console()
 def draw_console(self):
    for w in self.console.winfo_children():w.destroy()
    self.console_vars=[];self.live_peak_vars={}
    if not self.tracks:ttk.Label(self.console,text='Import tracks or extract stems to start mixing.',padding=25).pack(side='left')
    channels=[(i,t,t['name']) for i,t in enumerate(self.tracks)]+[(None,self.master_fx,'MASTER')]
    for i,t,name in channels:
        f=tk.Frame(self.console,bg=PANEL,padx=4,pady=3,highlightthickness=1,highlightbackground=GREEN if i is not None and i==self.console_selection else '#34454e');f.pack(side='left',fill='y',padx=3)
        tk.Label(f,text=name[:23],bg=PANEL,fg=GREEN,font=('Segoe UI',10,'bold'),width=12,wraplength=110).pack()
        tk.Label(f,text=t.get('bus','Direct') if i is not None else 'Stereo output',bg=PANEL,fg=MUTED).pack()
        ttk.Button(f,style='Mixer.TButton',text='Channel FX',command=lambda t=t,n=name:self.edit_strip(t,n)).pack(fill='x',pady=4)
        val=tk.DoubleVar(value=t['db']);self.console_vars.append(val);read=tk.StringVar(value=f"{t['db']:+.1f} dB")
        def changed(v,t=t,r=read):t['db']=float(v);r.set(f'{float(v):+.1f} dB');self.sync_live_mix()
        ttk.Label(f,text='FADER',foreground=MUTED).pack();tk.Scale(f,from_=12,to=-60,resolution=.5,variable=val,command=changed,showvalue=False,orient='vertical',length=90,bg=PANEL,fg=FG,troughcolor=BG,highlightthickness=0).pack();ttk.Label(f,textvariable=read).pack()
        peak=tk.StringVar(value=str(t.get('peak','—')));self.live_peak_vars[i]=peak;ttk.Label(f,textvariable=peak,foreground=MUTED).pack()
        if i is not None:
            for k in ['mute','solo']:
                v=tk.BooleanVar(value=t[k]);self.console_vars.append(v);ttk.Checkbutton(f,text=k.title(),variable=v,command=lambda t=t,k=k,v=v:(t.update({k:v.get()}),self.sync_live_mix())).pack(anchor='w')
            ttk.Button(f,style='Mixer.TButton',text='Select',command=lambda i=i:self.select_console(i)).pack(fill='x')
        else:ttk.Label(f,text='Live master gain',foreground=MUTED).pack()
 def select_console(self,i):
    self.console_selection=i;self.draw_console()
 def import_tracks(self,paths=None):
    if paths is None:paths=filedialog.askopenfilenames(filetypes=FORMATS)
    if not paths:return
    def load():return [{**E.defaults(),'name':Path(x).stem,'path':str(x),'audio':E.decode(x)[0],'bus':E.guess_bus(Path(x).stem)} for x in paths]
    def done(ts):self.tracks.extend(ts);self.refresh_mix()
    self.job('Decoding tracks…',load,done)
 def idx(self):return self.console_selection if self.console_selection is not None and self.console_selection<len(self.tracks) else None
 def remove_track(self):
    i=self.idx()
    if i is not None:self.tracks.pop(i);self.console_selection=None;self.refresh_mix()
 def toggle(self,k):
    i=self.idx()
    if i is not None:self.tracks[i][k]=not self.tracks[i][k];self.refresh_mix();self.mt.selection_set(str(i))
 def edit_selected(self):
    i=self.idx()
    if i is not None:self.edit_strip(self.tracks[i],self.tracks[i]['name'])
 def edit_strip(self,s,name):
    w=tk.Toplevel(self);w.title(name+' — Channel strip');w.configure(bg=BG);w.transient(self);w.grab_set(); v={}; rows=[('Input gain dB','input_db',-24,24),('High-pass Hz (0=off)','hp',0,500),('Low EQ 120 Hz dB','low',-18,18),('Mid EQ dB','mid',-18,18),('Mid frequency Hz','mid_hz',100,8000),('High EQ 8 kHz dB','high',-18,18),('Gate threshold dB','gate_db',-90,0),('Gate attack ms','gate_attack',1,100),('Gate hold ms','gate_hold',0,500),('Gate release ms','gate_release',5,1000),('Comp threshold dB','threshold',-60,0),('Comp ratio','ratio',1,20),('Comp attack ms','attack',1,100),('Comp release ms','release',5,1000),('Makeup dB','makeup',0,24),('Fader dB','db',-60,12),('Pan -1…+1','pan',-1,1)]
    for i,(label,key,lo,hi) in enumerate(rows):
        col=(i//9)*2; row=i%9; ttk.Label(w,text=label).grid(row=row,column=col,padx=8,pady=5,sticky='w');v[key]=tk.StringVar(value=str(s[key]));ttk.Entry(w,textvariable=v[key],width=10).grid(row=row,column=col+1,padx=8)
    for j,k in enumerate(['gate','comp','mute','solo']):v[k]=tk.BooleanVar(value=s[k]);ttk.Checkbutton(w,text=k.title(),variable=v[k]).grid(row=10,column=j,padx=5,pady=5)
    v['bus']=tk.StringVar(value=s['bus']);ttk.Label(w,text='Output bus (tracks only)').grid(row=11,column=0);ttk.Combobox(w,textvariable=v['bus'],values=['Direct','Drums','Instruments','Vocals'],state='readonly').grid(row=11,column=1,columnspan=2)
    def apply():
        try:
            new={}
            for _,k,lo,hi in rows:
                x=float(v[k].get());
                if not lo<=x<=hi:raise ValueError(f'{k}: range {lo} to {hi}')
                new[k]=x
            new.update({k:v[k].get() for k in ['gate','comp','mute','solo','bus']});s.update(new);self.refresh_mix();w.destroy()
        except Exception as ex:messagebox.showerror('Invalid setting',str(ex),parent=w)
    ttk.Button(w,text='Apply settings',command=apply).grid(row=12,column=0,columnspan=4,pady=12,sticky='ew')
 def snapshot(self):return [dict(t) for t in self.tracks],copy.deepcopy(self.buses),dict(self.master_fx)
 def rendered(self,snap):return E.render_mix(snap[0],44100,snap[1],snap[2])
 def show_meters(self,res):
    for i,peak in res[1].items():
        if i<len(self.tracks):self.tracks[i]['peak']=f'{peak:.1f} dBFS'
    self.meter.set(f'Master pre-safety {res[2]:.1f} dBFS  |  Output {res[3]:.1f} dBFS');self.refresh_mix()
 def preview_mix(self):
    snap=self.snapshot();self.job('Rendering mixer…',lambda:self.rendered(snap),lambda r:(self.show_meters(r),self.play(r[0])))
 def output(self):return filedialog.asksaveasfilename(defaultextension='.wav',filetypes=[('WAV','*.wav'),('MP3','*.mp3'),('FLAC','*.flac'),('M4A (watch / phone)','*.m4a')])
 def export_mix(self):
    path=self.output()
    if path:
        snap=self.snapshot()
        def work():r=self.rendered(snap);E.export_audio(path,r[0],44100);return r
        self.job('Exporting mix…',work,self.show_meters)
 def export_tracks(self):
    folder=filedialog.askdirectory();
    if folder:self.job('Exporting aligned raw WAVs…',lambda:E.aligned_export(self.snapshot()[0],Path(folder)/('Aligned_'+__import__('datetime').datetime.now().strftime('%Y%m%d_%H%M%S'))))
 def save_session(self):
    path=filedialog.asksaveasfilename(defaultextension='.stemstudio',filetypes=[('Stem Studio session','*.stemstudio')]);
    if not path:return
    if Path(path).exists():messagebox.showerror('Save','Choose a new project filename.');return
    Path(path).write_text(json.dumps({'tracks':[{k:v for k,v in t.items() if k!='audio'} for t in self.tracks],'buses':self.buses,'master':self.master_fx},indent=2),encoding='utf8');self.status.set('Session saved; audio referenced, not copied')
 def open_session(self):
    path=filedialog.askopenfilename(filetypes=[('Stem Studio session','*.stemstudio')]);
    if not path:return
    def work():
        d=json.loads(Path(path).read_text());return [{**E.defaults(),**t,'audio':E.decode(t['path'])[0]} for t in d['tracks']],d['buses'],d['master']
    def done(r):self.tracks,self.buses,self.master_fx=r;self.refresh_mix()
    self.job('Opening session…',work,done)
 def editor(self,p):
    self.heading(p,'Dance Editor','Drag to select • beat-locked cuts • preserve originals • export for iPhone / Apple Watch')
    self.buttons(p,[('Open song',self.open_song),('Analyze beats',self.beat_analyze),('Play splice',self.preview_cut),('Undo',self.undo_edit),('Export',self.export_edit)])
    self.job_text=tk.StringVar(value='Ready');ttk.Label(p,textvariable=self.job_text,foreground=MUTED).pack(anchor='w');self.dance_bar=ttk.Progressbar(p,mode='indeterminate',style='Job.Horizontal.TProgressbar');self.dance_bar.pack(fill='x',pady=(2,6))
    self.info=tk.StringVar(value='Open an audio file');ttk.Label(p,textvariable=self.info,foreground=GREEN,wraplength=740).pack(anchor='w')
    self.original_info=tk.StringVar(value='Original: —');ttk.Label(p,textvariable=self.original_info,foreground=MUTED,wraplength=740).pack(anchor='w')
    self.edited_info=tk.StringVar(value='Edited: —');ttk.Label(p,textvariable=self.edited_info,foreground=GREEN,wraplength=740).pack(anchor='w')
    self.tempo_edit=None;self.original_audio=None;self.original_bpm=None;self.current_bpm=None
    r=self.buttons(p,[('|< Start',lambda:self.seek_dance(0)),('-10 sec',lambda:self.seek_dance(self.dance_pos-10)),('Play / Resume',self.play_dance),('Pause',self.pause_dance),('Stop',self.stop_dance),('+10 sec',lambda:self.seek_dance(self.dance_pos+10))])
    self.clock=tk.StringVar(value='00:00.0 / 00:00.0 • Stopped');ttk.Label(r,textvariable=self.clock,foreground=GREEN).pack(side='right',padx=4)
    r=ttk.Frame(p);r.pack(fill='x');self.start=tk.StringVar(value='0');self.end=tk.StringVar(value='0');self.mode=tk.StringVar(value='Eight-count');self.anchor=tk.StringVar(value='1');self.fade=tk.StringVar(value='8')
    for label,var in [('Start sec',self.start),('End sec',self.end),('Count 1 beat #',self.anchor),('Fade ms',self.fade)]:ttk.Label(r,text=label).pack(side='left',padx=4);ttk.Entry(r,textvariable=var,width=7).pack(side='left')
    ttk.Combobox(r,textvariable=self.mode,values=['Free','Beat','Measure (4)','Eight-count'],state='readonly',width=14).pack(side='left',padx=6)
    self.buttons(p,[('Snap selection',self.snap_selection),('Remove middle',self.remove_middle),('Keep selection',self.keep_selection)])
    r=ttk.Frame(p);r.pack(fill='x');self.speed=tk.StringVar(value='100');ttk.Label(r,text='Tempo % (50–200)').pack(side='left');ttk.Entry(r,textvariable=self.speed,width=6).pack(side='left');ttk.Button(r,text='Apply tempo',command=self.change_tempo).pack(side='left',padx=5);ttk.Button(r,text='Reset Tempo (100%)',command=self.reset_tempo).pack(side='left',padx=5)
    self.wave=tk.Canvas(p,bg=PANEL,height=230,highlightthickness=0);self.wave.pack(fill='both',expand=True,pady=8);self.wave.bind('<Configure>',lambda e:self.draw());self.wave.bind('<Button-1>',self.drag_start);self.wave.bind('<B1-Motion>',self.drag_move);self.wave.bind('<ButtonRelease-1>',self.drag_end)
    ttk.Label(p,text='Click waveform to seek • Drag to select a cut • White line = playback position',foreground=MUTED).pack(anchor='w')
 def duration(self):return len(self.audio)/self.sr if self.audio is not None else 0.
 @staticmethod
 def stamp(t):
    n=max(0,round(t*10));return f'{n//600:02d}:{n%600//10:02d}.{n%10}'
 def draw_playhead(self):
    if not hasattr(self,'wave'):return
    c=self.wave;c.delete('playhead');d=self.duration()
    if d:
        x=min(max(0,self.dance_pos/d*c.winfo_width()),max(0,c.winfo_width()-1));h=c.winfo_height()
        c.create_line(x,0,x,h,fill='#ffffff',width=2,tags='playhead');c.create_polygon(x-6,0,x+6,0,x,9,fill='#ffffff',tags='playhead')
    self.clock.set(f'{self.stamp(self.dance_pos)} / {self.stamp(d)} • {self.dance_state}')
 def halt_dance(self):
    self.dance_token+=1;p=self.dance_proc;self.dance_proc=None
    if p and p.poll() is None:
        p.terminate()
        try:p.wait(timeout=1)
        except subprocess.TimeoutExpired:p.kill();p.wait(timeout=1)
 def invalidate_dance(self):
    self.stop_dance();self.wave_cache=None
    if self.dance_file:
        try:self.dance_file.unlink(missing_ok=True)
        except OSError:pass
        self.dance_file=None
 def stop_dance(self):
    self.halt_dance();self.dance_pos=0.;self.dance_state='Stopped';self.draw_playhead()
 def pause_dance(self):
    if self.dance_state=='Playing':self.halt_dance();self.dance_state='Paused';self.draw_playhead()
 def seek_dance(self,pos):
    if self.audio is None:return
    running=self.dance_state=='Playing';self.halt_dance();self.dance_pos=max(0.,min(self.duration(),pos));self.dance_state='Paused';self.draw_playhead()
    if running and self.dance_pos<self.duration():self.play_dance()
 def play_dance(self):
    if self.audio is None or self.dance_state=='Playing':return
    try:
        if hasattr(self,'live_mix'):self.live_mix.stop()
        # Stop other workspace previews without resetting this song's cursor.
        if self.player and self.player.poll() is None:self.player.terminate();self.player.wait(timeout=2)
        self.player=None
        if hasattr(self,'preview_path'):self.preview_path.unlink(missing_ok=True)
        if self.dance_pos>=self.duration():self.dance_pos=0.
        if self.dance_file is None:
            fd,name=tempfile.mkstemp(prefix='dance_transport_',suffix='.wav',dir=ROOT);os.close(fd);self.dance_file=Path(name)
            try:E.sf.write(self.dance_file,self.audio,self.sr,subtype='FLOAT')
            except Exception:self.dance_file.unlink(missing_ok=True);self.dance_file=None;raise
        self.dance_token+=1;token=self.dance_token
        flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
        p=subprocess.Popen([E.exe('ffplay'),'-hide_banner','-nodisp','-autoexit','-stats','-loglevel','info','-ss',f'{self.dance_pos:.6f}',str(self.dance_file)],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True,encoding='utf8',errors='replace',creationflags=flags)
        self.dance_proc=p;self.dance_state='Playing';self.draw_playhead()
        def reader():
            tail=[]
            try:
                for line in p.stderr:
                    m=re.search(r'^\s*(-?\d+(?:\.\d+)?)\s+M-[AV]:',line)
                    if m:self.q.put(('dance_clock',(token,float(m.group(1))),None))
                    elif line.strip():tail=(tail+[line.strip()])[-6:]
            finally:
                p.stderr.close();rc=p.wait();self.q.put(('dance_end',(token,rc,'\n'.join(tail)),None))
        threading.Thread(target=reader,daemon=True).start()
    except Exception as e:self.dance_state='Stopped';self.draw_playhead();messagebox.showerror('Playback',str(e))
 def open_song(self):
    if self.busy:return
    path=filedialog.askopenfilename(filetypes=FORMATS)
    if path:
        def done(r):
            self.invalidate_dance();self.audio,self.sr=r;self.source=path;self.undo=[];self.beats=[];self.original_audio=self.audio;self.tempo_edit=E.TempoEdit.original(self.audio);self.original_bpm=None;self.current_bpm=None;self.speed.set('100');self.end.set(f'{self.duration():.3f}');self.start.set('0');self.update_editor()
        self.job('Decoding song…',lambda:E.decode(path),done)
 def update_editor(self):
    if self.audio is not None:
        self.info.set(f'{Path(self.source).name} | {len(self.beats)} beat markers')
        original=len(self.original_audio)/self.sr;current=self.duration();rate=self.tempo_edit.rate
        obpm=f'{self.original_bpm:.1f} BPM (estimated)' if self.original_bpm is not None else 'BPM: analyze beats'
        cbpm=f'{self.current_bpm:.1f} BPM (estimated)' if self.current_bpm is not None else (f'~{self.original_bpm*rate:.1f} BPM (target)' if self.original_bpm is not None else 'BPM: analyze beats')
        self.original_info.set(f'Original: {self.stamp(original)}  |  100% tempo  |  {obpm}')
        self.edited_info.set(f'Edited: {self.stamp(current)}  |  {rate*100:g}% tempo  |  {cbpm}  |  Change {current-original:+.1f} sec')
        self.draw()
 def draw(self):
    c=self.wave;c.delete('all')
    if self.audio is None:self.draw_playhead();return
    w=max(c.winfo_width(),2);h=c.winfo_height();a=self.audio;size=len(a);dur=self.duration()
    try:
        x1=float(self.start.get())/dur*w;x2=float(self.end.get())/dur*w;c.create_rectangle(x1,0,x2,h,fill='#244a3c',outline='')
    except ValueError:pass
    if self.wave_cache is None or self.wave_cache[0]!=w:
        edges=np.linspace(0,size,w+1,dtype=int);peaks=[]
        for x in range(w):
            block=a[edges[x]:max(edges[x]+1,edges[x+1])];peaks.append(float(np.max(abs(block))) if len(block) else 0.)
        self.wave_cache=(w,peaks)
    for x,peak in enumerate(self.wave_cache[1]):c.create_line(x,h/2-peak*h*.44,x,h/2+peak*h*.44,fill=GREEN)
    try:anchor=int(self.anchor.get())-1
    except ValueError:anchor=0
    for i,b in enumerate(self.beats):
        x=b/dur*w;c.create_line(x,0,x,h,fill='#c3a45c' if (i-anchor)%8==0 else '#405665')
    self.draw_playhead()
 def drag_start(self,e):
    if self.audio is not None:self.drag_origin=e.x;self.drag_select=False
 def drag_move(self,e):
    if self.audio is None or not hasattr(self,'drag_origin'):return
    if abs(e.x-self.drag_origin)<4 and not self.drag_select:return
    self.drag_select=True;w=max(1,self.wave.winfo_width());d=self.duration();a,b=sorted([self.drag_origin,e.x]);self.start.set(f'{max(0,min(w,a))*d/w:.3f}');self.end.set(f'{max(0,min(w,b))*d/w:.3f}');self.draw()
 def drag_end(self,e):
    if self.audio is None or not hasattr(self,'drag_origin'):return
    if self.drag_select or abs(e.x-self.drag_origin)>=4:self.drag_move(e)
    else:self.seek_dance(e.x/max(1,self.wave.winfo_width())*self.duration())
    del self.drag_origin
 def beat_analyze(self):
    if self.audio is not None and not self.busy:
        audio,sr,original,known=self.audio,self.sr,self.original_audio,self.original_bpm
        def stage(msg):self.q.put(('stage',msg,None))
        def work():
            r=E.beatmap(audio,sr,stage)
            o=r[0] if audio is original else (known if known is not None else E.beatmap(original,sr,stage)[0])
            return r,o
        def done(result):
            r,o=result
            if self.audio is audio:
                self.original_bpm=o if o>0 else None;self.current_bpm=r[0] if r[0]>0 else None;self.beats=r[1];self.update_editor();self.status.set('Beat analysis complete; verify count 1 manually');self.job_text.set(f'Beat analysis complete • {r[0]:.1f} BPM • {len(r[1])} markers')
        self.job('Analyzing beats…',work,done)
 def bounds(self):return E.snap_cut(float(self.start.get()),float(self.end.get()),self.beats,self.mode.get(),int(self.anchor.get())-1)
 def snap_selection(self):
    try:a,b=self.bounds();self.start.set(f'{a:.6f}');self.end.set(f'{b:.6f}');self.draw()
    except Exception as e:messagebox.showerror('Selection',str(e))
 def preview_cut(self):
    if self.busy or self.audio is None:return
    try:
        a,b=self.bounds();state=self.tempo_edit;sr=self.sr;fade=float(self.fade.get())
        self.job('Preparing splice preview…',lambda:state.with_cut(sr,a,b,fade),lambda out:self.play(out.audio[max(0,int((a-4)*sr)):int((a+4)*sr)]))
    except Exception as e:messagebox.showerror('Splice',str(e))
 def commit_edit(self,new):
    self.invalidate_dance();self.undo.append((self.tempo_edit,self.beats,self.current_bpm));self.tempo_edit=new;self.audio=new.audio;self.beats=[];self.current_bpm=None;self.speed.set(f'{new.rate*100:g}');self.start.set('0');self.end.set(f'{self.duration():.3f}');self.update_editor()
 def cut_selection(self,keep=False):
    if self.busy or self.audio is None:return
    try:
        a,b=self.bounds();state=self.tempo_edit;sr=self.sr;fade=float(self.fade.get())
        self.job('Editing song…',lambda:state.with_cut(sr,a,b,fade,keep),self.commit_edit)
    except Exception as e:messagebox.showerror('Trim' if keep else 'Cut',str(e))
 def remove_middle(self):self.cut_selection(False)
 def keep_selection(self):self.cut_selection(True)
 def undo_edit(self):
    if self.busy:return
    if self.undo:
        self.invalidate_dance();self.tempo_edit,self.beats,self.current_bpm=self.undo.pop();self.audio=self.tempo_edit.audio;self.speed.set(f'{self.tempo_edit.rate*100:g}');self.start.set('0');self.end.set(f'{self.duration():.3f}');self.update_editor()
 def reset_tempo(self):
    if self.busy or self.audio is None:return
    self.speed.set('100');self.change_tempo()
 def change_tempo(self):
    if self.audio is not None and not self.busy:
        try:
            rate=float(self.speed.get())/100;state=self.tempo_edit;sr=self.sr
            if rate==state.rate:return
            self.job('Changing tempo…',lambda:state.with_rate(sr,rate),self.commit_edit)
        except Exception as e:messagebox.showerror('Tempo',str(e))
 def export_edit(self):
    if self.audio is not None:
        path=self.output()
        if path:self.job('Exporting dance edit…',lambda:E.export_audio(path,self.audio,self.sr))
 def separator(self,p):
    self.heading(p,'AI Stem Extraction','Local Demucs • source originals protected • sample before committing to a long recording')
    self.sep_input=tk.StringVar();self.sep_out=tk.StringVar(value=str(ROOT/'Separated'));self.model=tk.StringVar(value='htdemucs');self.device=tk.StringVar(value='cpu');self.shifts=tk.StringVar(value='1');self.two=tk.BooleanVar(value=False);self.recursive=tk.BooleanVar(value=True)
    self.sep_info=tk.StringVar(value='Select an audio file or a batch folder')
    for label,var,choose in [('Input audio / folder',self.sep_input,self.choose_sep),('Output folder',self.sep_out,lambda:self.sep_out.set(filedialog.askdirectory() or self.sep_out.get()))]:
        r=ttk.Frame(p);r.pack(fill='x',pady=5);ttk.Label(r,text=label,width=20).pack(side='left');ttk.Entry(r,textvariable=var).pack(side='left',fill='x',expand=True);ttk.Button(r,text='Browse',command=choose).pack(side='left')
    ttk.Label(p,textvariable=self.sep_info,foreground=GREEN).pack(anchor='w')
    r=ttk.Frame(p);r.pack(fill='x',pady=5);ttk.Label(r,text='Model').pack(side='left');ttk.Combobox(r,textvariable=self.model,values=['htdemucs','htdemucs_ft','htdemucs_6s'],state='readonly',width=18).pack(side='left',padx=6);ttk.Label(r,text='Device').pack(side='left');ttk.Combobox(r,textvariable=self.device,values=['cpu','cuda'],state='readonly',width=8).pack(side='left');ttk.Label(r,text='Passes').pack(side='left',padx=6);ttk.Combobox(r,textvariable=self.shifts,values=['1','2','4','8'],width=5,state='readonly').pack(side='left')
    ttk.Label(p,text='Standard: 4 stems | FT: fine-tuned 4 stems | 6s: adds guitar and piano (experimental)',foreground=MUTED).pack(anchor='w')
    r=ttk.Frame(p);r.pack(fill='x');ttk.Checkbutton(r,text='Vocals / instrumental only',variable=self.two).pack(side='left');ttk.Checkbutton(r,text='Include subfolders',variable=self.recursive).pack(side='left');self.sample_start=tk.StringVar(value='0');ttk.Label(r,text='Sample start (sec)').pack(side='left',padx=5);ttk.Entry(r,textvariable=self.sample_start,width=8).pack(side='left')
    self.buttons(p,[('Extract file',self.separate),('1-min test',lambda:self.separate(True)),('Batch folder',self.batch_folder),('Cancel',self.cancel_sep),('Clear',self.clear_sep),('Import WAVs',self.import_tracks)])
    self.sep_status=tk.StringVar(value='Ready');ttk.Label(p,textvariable=self.sep_status,foreground=GREEN).pack(anchor='w');self.sep_progress=ttk.Progressbar(p,maximum=100,style='Job.Horizontal.TProgressbar');self.sep_progress.pack(fill='x',pady=4);ttk.Label(p,text='Overall queue (completed items)',foreground=MUTED).pack(anchor='w');self.batch_progress=ttk.Progressbar(p,maximum=100,style='Job.Horizontal.TProgressbar');self.batch_progress.pack(fill='x',pady=4)
    self.log=tk.Text(p,bg=PANEL,fg=FG,wrap='word',height=10);self.log.pack(fill='both',expand=True)
 def choose_sep(self):
    if self.busy:return
    p=filedialog.askopenfilename(filetypes=FORMATS)
    if p:
        self.sep_input.set(p)
        try:self.sep_info.set(f'{Path(p).name} • {self.stamp(B.duration(p))}')
        except Exception as e:self.sep_info.set(str(e))
 def clear_sep(self):
    if self.busy:return
    self.sep_input.set('');self.sep_info.set('Select an audio file or batch folder');self.sep_status.set('Ready');self.log.delete('1.0','end');self.sep_progress['value']=0;self.batch_progress['value']=0
 def separate(self,sample=False):
    try:
        src=Path(self.sep_input.get());d=B.duration(src);a=float(self.sample_start.get()) if sample else None
        if sample and not 0<=a<d:raise ValueError('Sample start is outside the recording')
        self.start_queue([(src,a,min(d,a+60) if sample else None,src.stem+(' - Test' if sample else ''))])
    except Exception as e:messagebox.showerror('Extraction',str(e))
 def batch_folder(self):
    if self.busy:return
    folder=filedialog.askdirectory()
    if not folder:return
    try:
        files=B.scan(folder,self.recursive.get(),self.sep_out.get())
        if not files:raise ValueError('No audio files found')
        if messagebox.askyesno('Batch extraction',f'Queue {len(files)} recordings? Completed matching jobs will be skipped.'):
            self.sep_input.set(folder);self.sep_info.set(f'{len(files)} recordings queued');self.start_queue([(p,None,None,p.stem) for p in files])
    except Exception as e:messagebox.showerror('Batch',str(e))
 def start_queue(self,items):
    if self.busy:return
    base=self.sep_out.get();model=self.model.get();dev=self.device.get();shifts=self.shifts.get();two=self.two.get()
    self.cancel_event.clear();self.sep_progress['value']=0;self.batch_progress['value']=0;self.log.delete('1.0','end');self.show('AI Separation')
    def work():return B.run(items,base,model,dev,shifts,two,self.cancel_event,lambda k,v:self.q.put((k,v,None)),lambda p:setattr(self,'process',p))
    def done(r):
        paths,failed,canceled=r;self.sep_status.set(f'{"Canceled" if canceled else "Finished"} • {len(paths)} stem files • {len(failed)} failed recordings');self.status.set(self.sep_status.get())
        if len(items)==1 and paths and not canceled and not failed and messagebox.askyesno('Extraction complete','Import these stems into the mixer?'):self.import_tracks(paths);self.show('Studio Mixer')
    self.job('Extracting stems…',work,done)
 def cancel_sep(self):
    self.cancel_event.set()
    if self.process and self.process.poll() is None:self.process.terminate()
 def live_sets(self,p):
    self.heading(p,'Live Set Editor','Keep original recording intact • review song boundaries • queue lossless segments')
    self.live_path=tk.StringVar();self.live_info=tk.StringVar(value='Open a recording');self.live_mark=tk.StringVar(value='60');self.live_names=tk.Text(p,height=8,bg=PANEL,fg=FG)
    self.buttons(p,[('Open live set',self.open_live),('Suggest silence boundaries',self.suggest_live),('Audition marker',self.audition_live),('Add marker',self.add_live),('Queue songs',self.queue_live)])
    ttk.Label(p,textvariable=self.live_path,wraplength=800).pack(anchor='w');ttk.Label(p,textvariable=self.live_info,foreground=GREEN).pack(anchor='w');r=ttk.Frame(p);r.pack(fill='x');ttk.Label(r,text='Marker in seconds').pack(side='left');ttk.Entry(r,textvariable=self.live_mark,width=12).pack(side='left');ttk.Button(r,text='Stop audition',command=self.stop).pack(side='left')
    ttk.Label(p,text='One song-start marker per line: seconds | optional song name. First song begins at zero.',foreground=MUTED,wraplength=800).pack(anchor='w',pady=8);self.live_names.pack(fill='both',expand=True);self.live_names.insert('1.0','0 | Song 01\n')
    ttk.Label(p,text='Automatic suggestions use quiet gaps, not reliable song recognition. Edit and review before processing. Uses extraction settings from AI Separation.',wraplength=800,foreground=MUTED).pack(anchor='w',pady=8)
 def open_live(self):
    if self.busy:return
    p=filedialog.askopenfilename(filetypes=FORMATS)
    if p:
        try:self.live_info.set(f'Duration: {self.stamp(B.duration(p))}');self.live_path.set(p);self.live_names.delete('1.0','end');self.live_names.insert('1.0','0 | Song 01\n')
        except Exception as e:messagebox.showerror('Live set',str(e))
 def suggest_live(self):
    p=self.live_path.get()
    if not p:return
    def done(points):
        self.live_names.delete('1.0','end');self.live_names.insert('1.0',''.join(f'{x:.3f} | Song {i+1:02d}\n' for i,x in enumerate([0]+points)))
    if messagebox.askyesno('Suggest boundaries','Replace current marker list with quiet-gap suggestions?'):self.job('Detecting quiet gaps…',lambda:B.split_candidates(p),done)
 def add_live(self):
    self.live_names.insert('end',f'{self.live_mark.get()} | \n')
 def audition_live(self):
    try:
        p=self.live_path.get();x=float(self.live_mark.get());self.stop();self.player=subprocess.Popen([E.exe('ffplay'),'-nodisp','-autoexit','-loglevel','error','-ss',str(max(0,x-5)),'-t','10',p],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=B.FLAGS)
    except Exception as e:messagebox.showerror('Audition',str(e))
 def queue_live(self):
    try:
        rows=[line.partition('|') for line in self.live_names.get('1.0','end').splitlines() if line.strip()];points=[float(a.strip()) for a,_,b in rows];names=[b.strip() for a,_,b in rows]
        if not points or points[0]!=0:raise ValueError('First marker must be 0')
        items=B.sections(self.live_path.get(),points[1:],names)
        if messagebox.askyesno('Queue live set',f'Extract {len(items)} songs independently?'):self.start_queue(items)
    except Exception as e:messagebox.showerror('Live set',str(e))
 def restoration(self,p):
    self.heading(p,'Restoration Rack','Non-destructive traditional cleanup • render and audition • presets • original remains untouched')
    self.rinfo=tk.StringVar(value='Open an original recording');ttk.Label(p,textvariable=self.rinfo,foreground=GREEN).pack(anchor='w')
    self.buttons(p,[('Open recording',self.open_restore),('Play original',lambda:self.play(self.raw_restore) if self.raw_restore is not None else None),('Render & audition',self.render_restore),('Stop',self.stop),('Export restored',self.export_restore)])
    self.rpreset=tk.StringVar(value='Natural');r=ttk.Frame(p);r.pack(fill='x',pady=8);ttk.Label(r,text='Preset').pack(side='left');ttk.Combobox(r,textvariable=self.rpreset,values=list(E.RESTORE_PRESETS),state='readonly').pack(side='left');ttk.Button(r,text='Apply preset',command=self.restore_preset).pack(side='left',padx=5)
    self.rv={k:(tk.BooleanVar(value=v) if isinstance(v,bool) else tk.DoubleVar(value=v)) for k,v in E.RESTORE_PRESETS['Natural'].items()};self.rv['bypass']=tk.BooleanVar(value=False)
    for key,title in [('bypass','Bypass all processing'),('hum','Hum removal (fundamental and 3 harmonics)'),('hiss','Conservative FFT noise reduction')]:ttk.Checkbutton(p,text=title,variable=self.rv[key]).pack(anchor='w',pady=4)
    for key,title,lo,hi in [('hum_amount','Hum reduction %',0,100),('hiss_db','Hiss reduction dB',0,15),('wet','Processed blend %',0,100)]:
        row=ttk.Frame(p,padding=8);row.pack(fill='x');ttk.Label(row,text=title,width=23).pack(side='left');ttk.Scale(row,from_=lo,to=hi,variable=self.rv[key]).pack(side='left',fill='x',expand=True);ttk.Entry(row,textvariable=self.rv[key],width=8).pack(side='left',padx=8)
    row=ttk.Frame(p);row.pack(fill='x');ttk.Label(row,text='Mains frequency').pack(side='left');ttk.Combobox(row,textvariable=self.rv['hum_hz'],values=[50,60],state='readonly',width=8).pack(side='left');self.buttons(p,[('Save custom preset',self.save_restore_preset),('Load custom preset',self.load_restore_preset)])
    ttk.Label(p,text='AI hash removal, de-reverb and click repair are not implemented in Preview 2. Hiss processing may introduce artifacts; compare against the original.',wraplength=780,foreground=MUTED).pack(anchor='w',pady=10)
 def restore_preset(self):
    for k,v in E.RESTORE_PRESETS[self.rpreset.get()].items():self.rv[k].set(v)
    self.rv['bypass'].set(False)
 def restore_settings(self):
    s={k:v.get() for k,v in self.rv.items()}
    for k,lo,hi in [('hum_amount',0,100),('hiss_db',0,15),('wet',0,100),('hum_hz',50,60)]:
        if not lo<=s[k]<=hi:raise ValueError(f'{k} outside range')
    return s
 def save_restore_preset(self):
    path=filedialog.asksaveasfilename(defaultextension='.json',filetypes=[('Preset','*.json')]);
    if path:
        try:
            with open(path,'x',encoding='utf8') as f:json.dump(self.restore_settings(),f,indent=2)
        except Exception as e:messagebox.showerror('Preset',str(e))
 def load_restore_preset(self):
    path=filedialog.askopenfilename(filetypes=[('Preset','*.json')]);
    if path:
        try:
            data=json.loads(Path(path).read_text());old=self.restore_settings()
            try:
                for k,v in self.rv.items():v.set(data[k])
                self.restore_settings()
            except Exception:
                for k,v in old.items():self.rv[k].set(v)
                raise
        except Exception as e:messagebox.showerror('Preset',str(e))
 def open_restore(self):
    path=filedialog.askopenfilename(filetypes=FORMATS)
    if path:
        def done(r):self.raw_restore=r[0];self.restored=None;self.rinfo.set(Path(path).name)
        self.job('Loading recording…',lambda:E.decode(path),done)
 def render_restore(self):
    if self.raw_restore is None:return
    try:s=self.restore_settings();a=self.raw_restore;self.job('Rendering restoration…',lambda:E.restore(a,44100,s),self.play)
    except Exception as e:messagebox.showerror('Restoration',str(e))
 def export_restore(self):
    if self.raw_restore is None:return
    try:
        s=self.restore_settings();a=self.raw_restore;path=self.output()
        if path:self.job('Exporting restoration…',lambda:E.export_audio(path,E.restore(a,44100,s),44100))
    except Exception as e:messagebox.showerror('Restoration',str(e))
 def detective(self,p):
    self.heading(p,'Stem Detective','Scan active audio samples • review tentative instrument labels • approve into local SQLite catalog')
    self.use_ai=tk.BooleanVar(value=False);ttk.Checkbutton(p,text='Optional AI tagging (AudioSet model; downloads on first use)',variable=self.use_ai).pack(anchor='w')
    self.buttons(p,[('Scan folder recursively',self.scan),('Play sample',self.sample_track),('Approve label',self.approve),('Open session in mixer',self.detect_mix),('Export organized copies',self.organized)])
    self.dt=ttk.Treeview(p,columns=('file','label','duration','status'),show='headings');
    for col,w in zip(self.dt['columns'],[260,260,90,110]):self.dt.heading(col,text=col.title());self.dt.column(col,width=w)
    self.dt.pack(fill='both',expand=True);self.dt.bind('<<TreeviewSelect>>',self.detail)
    self.evidence=tk.StringVar(value='Select a track to review evidence');ttk.Label(p,textvariable=self.evidence,wraplength=850).pack(fill='x',pady=8)
 def scan(self):
    folder=filedialog.askdirectory();ai=self.use_ai.get()
    if not folder:return
    def work():
        out=[]
        for path in sorted(Path(folder).rglob('*')):
            if not path.is_file() or path.suffix.lower() not in E.AUDIO:continue
            try:
                r=E.analyze(path);s=r.pop('samples');
                if ai and len(s):
                    try:r['evidence']+=' | AI tags: '+', '.join(f"{x['label']} ({x['score']:.2f})" for x in E.ai_labels(s[:22050*10]))
                    except Exception as e:r['evidence']+=f' | AI unavailable: {e}'
                r['path']=str(path);out.append(r)
            except Exception as e:out.append(dict(path=str(path),label='Read error',duration=0,evidence=str(e)))
        return out
    def done(out):
        self.det=out;self.dt.delete(*self.dt.get_children())
        for i,r in enumerate(out):
            old=self.db.execute('select label from labels where path=?',(r['path'],)).fetchone();r['approved']=bool(old)
            if old:r['label']=old[0]
            self.dt.insert('','end',iid=str(i),values=(Path(r['path']).name,r['label'],f"{r['duration']:.1f}s",'Approved' if old else 'Review'))
        self.status.set(f'{len(out)} tracks scanned')
    self.job('Scanning audio files…',work,done)
 def det_index(self):return int(self.dt.selection()[0]) if self.dt.selection() else None
 def detail(self,_=None):
    i=self.det_index()
    if i is not None:self.evidence.set(self.det[i]['path']+'\n'+self.det[i]['evidence'])
 def sample_track(self):
    i=self.det_index()
    if i is not None:
        def work():
            a,sr=E.decode(self.det[i]['path']);n=sr*8;starts=range(0,len(a),n);start=max(starts,key=lambda x:float(np.mean(a[x:x+n]**2)));return a[start:start+n]
        self.job('Preparing active sample…',work,self.play)
 def approve(self):
    from tkinter.simpledialog import askstring
    i=self.det_index()
    if i is None:return
    r=self.det[i];label=askstring('Approve instrument','Instrument label:',initialvalue=r['label'],parent=self)
    if label and label.strip():
        r['label']=label.strip();r['approved']=True;self.db.execute('insert or replace into labels values(?,?,?)',(r['path'],r['label'],r['evidence']));self.db.commit();self.dt.item(str(i),values=(Path(r['path']).name,r['label'],f"{r['duration']:.1f}s",'Approved'));self.refresh_library()
 def detect_mix(self):
    paths=[self.det[int(i)]['path'] for i in self.dt.selection()]
    if not paths:return
    folder=Path(paths[0]).parent;rows=[r for r in self.det if Path(r['path']).parent==folder and r['label']!='Read error']
    if not messagebox.askyesno('Open folder','Import all readable audio in this track’s folder at time zero?'):return
    def work():
        out=[]
        for r in rows:
            label=r['label'] if r.get('approved') else Path(r['path']).stem
            out.append({**E.defaults(),'name':label,'path':r['path'],'audio':E.decode(r['path'])[0],'bus':E.guess_bus(label)})
        return out
    def done(ts):self.tracks.extend(ts);self.refresh_mix();self.show('Studio Mixer')
    self.job('Opening tracks at common start…',work,done)
 def organized(self):
    folder=filedialog.askdirectory();rows=[r for r in self.det if r.get('approved')]
    if not folder or not rows:return
    def work():
        dest=Path(folder)/('Organized_'+__import__('datetime').datetime.now().strftime('%Y%m%d_%H%M%S_%f'));dest.mkdir()
        for i,r in enumerate(rows,1):
            src=Path(r['path']);d=dest/E.safe_name(src.parent.name);d.mkdir(exist_ok=True);shutil.copy2(src,d/f'{i:04d} - {E.safe_name(r["label"])}{src.suffix}')
        return dest
    self.job('Copying approved tracks…',work,lambda d:self.status.set(str(d)))
 def library(self,p):
    self.heading(p,'Music Library','Approved instrument catalog • import iTunes / local music folders through Dance Editor or Mixer')
    self.buttons(p,[('Refresh catalog',self.refresh_library),('Open local audio',lambda:(self.show('Dance Editor'),self.open_song()))])
    self.lt=ttk.Treeview(p,columns=('label','path'),show='headings');self.lt.heading('label',text='Instrument');self.lt.heading('path',text='Original path');self.lt.column('label',width=180);self.lt.column('path',width=650);self.lt.pack(fill='both',expand=True);self.refresh_library()
 def refresh_library(self):
    self.lt.delete(*self.lt.get_children())
    for path,label in self.db.execute('select path,label from labels order by label,path'):self.lt.insert('','end',values=(label,path))
 def about(self,p):
    self.heading(p,'Setup & About','Stem Studio Preview 5.2 • The Gilbert Collective')
    ttk.Label(p,text='Python 3.11 64-bit recommended. FFmpeg and FFplay must be on PATH.\nOptional Demucs and AudioSet model require separate setup and initial downloads.\nOffline render mixer: no live fader automation or VST plugins yet.\nBeat detection is estimated; manually verify the first count.\nTracks imported at a common time zero. Source files are never renamed or overwritten.\nMaster ceiling uses whole-mix gain reduction, not a dynamic limiter.\nApple companion app is planned, not included in this preview.',justify='left',wraplength=850).pack(anchor='w')
    self.buttons(p,[('Check installed tools',self.check_tools)])
    self.check=tk.StringVar();ttk.Label(p,textvariable=self.check,wraplength=800).pack(anchor='w')
 def check_tools(self):
    import importlib.util
    self.check.set('\n'.join([f'{n}: {shutil.which(n) or "Not on PATH"}' for n in ['ffmpeg','ffplay']]+[f'{n}: {"Installed" if importlib.util.find_spec(n) else "Missing"}' for n in ['numpy','scipy','soundfile','librosa','demucs','torch','transformers']]))
if __name__=='__main__':
    with (ROOT/'startup.log').open('a',encoding='utf-8',buffering=1) as log:
        if sys.stdout is None:sys.stdout=log
        if sys.stderr is None:sys.stderr=log
        try:
            if '--classic' in sys.argv:
                App().mainloop()
            else:
                try:
                    import studio
                except ImportError:
                    traceback.print_exc(file=log)
                    App().mainloop()
                else:
                    studio.main()
        except Exception as e:
            traceback.print_exc(file=log)
            if os.name=='nt':ctypes.windll.user32.MessageBoxW(0,str(e)+'\n\nStartup log: '+str(ROOT/'startup.log'),'Stem Studio',0x10)
            else:raise
