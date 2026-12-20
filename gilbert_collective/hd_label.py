import re
from PIL import Image, ImageDraw, ImageFont
import qrcode

def interface(specs):
    explicit=re.search(r'(?im)^\s*Interface:\s*(SATA|IDE|PATA|NVMe|SAS|Other|Unknown)\s*$',specs or '')
    if explicit: return {'PATA':'IDE','NVME':'NVMe'}.get(explicit[1].upper(),explicit[1].upper() if explicit[1].upper() in ('SATA','IDE','SAS') else explicit[1].title())
    types=[name for name,pattern in [('SATA',r'\b(?:sata|serial ata)\b'),('IDE',r'\b(?:ide|pata|parallel ata)\b'),('NVMe',r'\b(?:nvme|nvm express)\b'),('SAS',r'\b(?:sas|serial attached scsi)\b')] if re.search(pattern,specs or '',re.I)]
    return types[0] if len(types)==1 else 'SATA' if not types else 'Unknown'

def storage(n):
    if n is None: return 'Unknown'
    for unit,div in [('TB',10**12),('GB',10**9),('MB',10**6)]:
        if n>=div: return f'{n/div:.3g} {unit}'
    return f'{n:,} B'

def draw_hd(item, report, width, height=320):
    img=Image.new('RGB',(width,height),'white'); d=ImageDraw.Draw(img)
    def line(value,x,y,r,b,size,white=False,minimum=13):
        value=' '.join(str(value or '').split())
        while True:
            f=ImageFont.truetype('DejaVuSans-Bold.ttf',size)
            if d.textlength(value,font=f)<=r-x-6 or size<=minimum: break
            size-=1
        if d.textlength(value,font=f)>r-x-6:
            while value and d.textlength(value+'…',font=f)>r-x-6: value=value[:-1]
            value+='…'
        d.text(((x+r)//2,(y+b)//2),value,font=f,fill='white' if white else 'black',anchor='mm')
    d.rounded_rectangle((6,6,width-7,height-7),radius=16,outline='black',width=5)
    d.rounded_rectangle((16,16,width-17,59),radius=5,fill='black')
    line('THE GILBERT COLLECTIVE',20,16,width-21,59,29,True)
    qr=qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,box_size=1,border=4)
    qr.add_data(item['qr']); qr.make(fit=True)
    q=qr.make_image().convert('RGB'); side=204; scale=side//q.width
    if scale<2: raise ValueError('QR payload too long for compact HD label.')
    q=q.resize((q.width*scale,q.height*scale),Image.Resampling.NEAREST)
    qrleft=width-17-side
    img.paste(q,(qrleft+(side-q.width)//2,64+(side-q.height)//2))
    middle=16+int((qrleft-16)*.46)
    d.line((middle,70,middle,186),fill='black',width=2)
    line(item['id'],18,65,middle-4,127,48)
    line(item['name'],18,128,middle-4,185,32)
    report=report or {}; cap=item['capacity'] or storage(report.get('capacity_bytes'))
    cap=re.sub(r'(?i)(\d)\s*(gb|tb|mb|pb)\b',lambda m:m[1]+' '+m[2].upper(),cap)
    line(cap,middle+4,64,qrleft-4,110,38)
    free=report.get('volume_free_bytes'); total=report.get('volume_total_bytes')
    free_text='Free: not measured' if free is None else 'Vol free: '+storage(free)+(f' ({100*free/total:.0f}%)' if total else '')
    line(free_text,middle+4,109,qrleft-4,146,21)
    d.rounded_rectangle((middle+7,149,qrleft-7,183),radius=5,fill='black')
    health=report.get('health') or 'Unknown'
    line('OS health: '+health,middle+10,149,qrleft-10,183,21,True)
    d.line((15,194,qrleft-6,194),fill='black',width=3)
    counts=report.get('counts',{}); partial=report.get('status')=='partial'
    for i,(title,key) in enumerate([('PHOTOS','photos'),('VIDEOS','videos'),('DOCS','documents')]):
        x=16+(qrleft-32)*i//3; r=16+(qrleft-32)*(i+1)//3
        if i: d.line((x,201,x,265),fill='black',width=2)
        # Monochrome vector icons, legible at 360 dpi on 24 mm tape.
        ix=x+10; iy=204
        if key=='photos':
            d.rounded_rectangle((ix,iy+3,ix+28,iy+22),radius=3,outline='black',width=2)
            d.rectangle((ix+7,iy,ix+18,iy+4),fill='black')
            d.ellipse((ix+9,iy+6,ix+20,iy+17),outline='black',width=2)
        elif key=='videos':
            d.rounded_rectangle((ix,iy+3,ix+19,iy+21),radius=3,outline='black',width=2)
            d.polygon([(ix+19,iy+8),(ix+28,iy+3),(ix+28,iy+21),(ix+19,iy+16)],fill='black')
        else:
            d.polygon([(ix+4,iy),(ix+19,iy),(ix+26,iy+7),(ix+26,iy+24),(ix+4,iy+24)],outline='black',width=2)
            d.line((ix+19,iy,ix+19,iy+7,ix+26,iy+7),fill='black',width=2)
            for yy in (11,16,20):d.line((ix+8,iy+yy,ix+21,iy+yy),fill='black',width=2)
        line(title,x+42,199,r-4,229,20)
        n=counts.get(key); value='—' if n is None else f'{n:,}'+('+' if partial else '')
        line(value,x+4,230,r-4,268,35)
    d.rounded_rectangle((16,276,width-17,303),radius=5,fill='black')
    status=('LAST SCAN: '+report['created'][:10]+' · '+('PARTIAL' if partial else 'ONE VOLUME')) if report.get('created') else 'NOT SCANNED'
    line(interface(item.get('specs',''))+' · '+status,20,276,width-21,303,18,True)
    return img
