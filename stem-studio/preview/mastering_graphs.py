"""Interactive mastering response plots; controls and audio share the same parameters."""
import math
import numpy as np
from PySide6.QtCore import Qt,QPointF
from PySide6.QtGui import QPainter,QColor,QPen,QPainterPath
from PySide6.QtWidgets import QWidget

import mastering as M

class ProcessorGraph(QWidget):
    def __init__(self,page,kind):
        super().__init__();self.page=page;self.kind=kind;self.drag=None
        self.setMinimumHeight(180);self.setMouseTracking(True)

    def rects(self):
        return 42.,14.,max(43.,self.width()-18.),max(15.,self.height()-27.)

    def point(self,x,y):
        l,t,r,b=self.rects()
        return QPointF(l+x*(r-l),b-y*(b-t))

    def grid(self,p,x,y):
        p.setPen(QColor("#324253"))
        for v,txt in x:
            q=self.point(v,0);p.drawLine(q,self.point(v,1));p.drawText(QPointF(q.x()-9,q.y()+16),txt)
        for v,txt in y:
            q=self.point(0,v);p.drawLine(q,self.point(1,v));p.drawText(QPointF(3,q.y()+4),txt)

    def eq_xy(self,f,g):
        return math.log(max(20,f)/20)/math.log(1000),(g+18)/36

    def curve(self,p,x,y,color):
        path=QPainterPath()
        for i,(a,b) in enumerate(zip(x,y)):
            q=self.point(float(a),float(np.clip(b,0,1)))
            if i:path.lineTo(q)
            else:path.moveTo(q)
        p.setPen(QPen(QColor(color),2));p.drawPath(path)

    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing);p.fillRect(self.rect(),QColor("#151e29"))
        settings=self.page.settings()
        if self.kind=="eq":
            self.grid(p,[(self.eq_xy(f,0)[0],str(f) if f<1000 else f"{f//1000}k") for f in (20,50,100,200,500,1000,2000,5000,10000,20000)],[(float((g+18)/36),str(g)) for g in (-18,-12,-6,0,6,12,18)])
            fs=np.geomspace(20,20000,420);rate=self.page.info.rate if self.page.info else 44100
            response=np.zeros_like(fs)
            if settings.eq_enabled:
                for (f,g,q),kind in zip(settings.parametric,settings.filter_types):
                    if f<rate*.48:response+=biquad_response(fs,f,g,q,kind,rate)
                for f,g in zip(M.BANDS,settings.eq):
                    if g and f<rate*.48:response+=biquad_response(fs,f,g,1.4,"Bell",rate)
            self.curve(p,np.linspace(0,1,len(fs)),(response+18)/36,"#4ce2b1")
            for i,(f,g,q) in enumerate(settings.parametric):
                at=self.point(*self.eq_xy(f,g));p.setBrush(QColor("#4ce2b1"));p.setPen(QColor("#0a2229"));p.drawEllipse(at,10,10);p.drawText(QPointF(at.x()-4,at.y()+4),str(i+1))
        else:
            self.grid(p,[(i/6,str(-60+i*10)) for i in range(7)],[(i/6,str(-60+i*10)) for i in range(7)])
            x=np.linspace(-60,0,241);t=settings.threshold;r=settings.ratio;k=settings.knee
            y=x.copy()
            if settings.compressor:
                y=np.where(x>t,t+(x-t)/r,x)
                if k>0:
                    knee=(x>t-k/2)&(x<t+k/2);y[knee]=x[knee]+(1/r-1)*(x[knee]-t+k/2)**2/(2*k)
                y+=M.compressor_makeup(settings)
            self.curve(p,(x+60)/60,(x+60)/60,"#536577")
            self.curve(p,(x+60)/60,(y+60)/60,"#4ce2b1")
            q=self.point((t+60)/60,(t+60)/60);p.setBrush(QColor("#4ce2b1"));p.setPen(QColor("#0a2229"));p.drawEllipse(q,8,8)
            p.drawEllipse(self.point(1,(t+(0-t)/r+60)/60),8,8)
        p.end()

    def mousePressEvent(self,e):
        l,t,r,b=self.rects();pos=e.position()
        if self.kind=="eq":
            points=[self.point(*self.eq_xy(f,g)) for f,g,q in self.page.settings().parametric]
            self.drag=min(range(len(points)),key=lambda i:(points[i].x()-pos.x())**2+(points[i].y()-pos.y())**2)
        else:self.drag="ratio" if pos.x()>r-24 else "threshold"
        self.mouseMoveEvent(e)

    def mouseMoveEvent(self,e):
        if self.drag is None:return
        l,t,r,b=self.rects();x=np.clip((e.position().x()-l)/(r-l),0,1);y=np.clip((b-e.position().y())/(b-t),0,1)
        if self.kind=="eq":
            f,g,q=self.page.param[self.drag];f.setValue(round(20*1000**x));g.setValue(round(np.clip(y*36-18,-12,12),1))
        elif self.drag=="threshold":self.page.controls["threshold"].setValue(round(x*60-60,1))
        else:
            t=self.page.controls["threshold"].value();out=y*60-60
            self.page.controls["ratio"].setValue(float(np.clip(-t/max(.01,out-t),1,10)))
        self.update()

    def mouseReleaseEvent(self,e):self.drag=None


def biquad_response(fs,f,g,q,kind,rate):
    # RBJ cookbook, matching FFmpeg's Q-based biquad filters.
    w=2*np.pi*f/rate;c=np.cos(w);a=np.sin(w)/(2*q);A=10**(g/40)
    if kind=="Bell":b=[1+a*A,-2*c,1-a*A];d=[1+a/A,-2*c,1-a/A]
    elif kind=="Low pass":b=[(1-c)/2,1-c,(1-c)/2];d=[1+a,-2*c,1-a]
    elif kind=="High pass":b=[(1+c)/2,-(1+c),(1+c)/2];d=[1+a,-2*c,1-a]
    elif kind=="Notch":b=[1,-2*c,1];d=[1+a,-2*c,1-a]
    else:
        v=2*np.sqrt(A)*a
        if kind=="Low shelf":
            b=[A*((A+1)-(A-1)*c+v),2*A*((A-1)-(A+1)*c),A*((A+1)-(A-1)*c-v)]
            d=[(A+1)+(A-1)*c+v,-2*((A-1)+(A+1)*c),(A+1)+(A-1)*c-v]
        else:
            b=[A*((A+1)+(A-1)*c+v),-2*A*((A-1)+(A+1)*c),A*((A+1)+(A-1)*c-v)]
            d=[(A+1)-(A-1)*c+v,2*((A-1)-(A+1)*c),(A+1)-(A-1)*c-v]
    z=np.exp(-2j*np.pi*fs/rate);return 20*np.log10(np.maximum(1e-9,np.abs((b[0]+b[1]*z+b[2]*z*z)/(d[0]+d[1]*z+d[2]*z*z))))
