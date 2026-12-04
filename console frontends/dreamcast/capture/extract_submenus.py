"""Bake the BIOS foreground draw strips into transparent, native-resolution artwork."""
import argparse, ctypes, sqlite3, struct
from functools import lru_cache
from pathlib import Path
import numpy as np
from PIL import Image

def bake(dbpath, mode, near, far):
    db=sqlite3.connect(dbpath); db.row_factory=sqlite3.Row
    frame=db.execute('select render_gen from pvr_draw_events where type=1 group by render_gen order by count(*) desc limit 1').fetchone()
    if not frame:raise ValueError(f'Missing draw data in {dbpath}')
    generation=frame[0]
    canvas=np.zeros((480,640,4),np.float32)
    @lru_cache(None)
    def texture(digest,w,h,tcw):
        raw=db.execute('select bytes from textures where digest=?',(digest,)).fetchone()[0]
        pix=np.frombuffer(raw,'<u2')
        if not tcw&(1<<26):
            y,x=np.indices((h,w)); remaining=min(w,h)
            index=(x//remaining+y//remaining)*remaining**2
            for i in range(remaining.bit_length()-1):
                index+=(((y>>i)&1)+2*((x>>i)&1))<<(2*i)
            pix=pix[index]
        else:pix=pix[:w*h].reshape(h,w)
        fmt=(tcw>>27)&7
        if fmt==2: values=[((pix>>s)&15)/15 for s in (8,4,0,12)]
        elif fmt==1: values=[(pix>>11)/31,((pix>>5)&63)/63,(pix&31)/31,np.ones_like(pix)]
        elif fmt==0: values=[((pix>>s)&31)/31 for s in (10,5,0)]+[pix>>15]
        else:raise ValueError(fmt)
        return np.stack(values,axis=-1)
    tris=[]
    for r in db.execute('select * from pvr_draw_events where render_gen=? and type=1 order by id',(generation,)):
        vs=db.execute('select x_bits,y_bits,z_bits,u_bits,v_bits,base_color from pvr_draw_vertices where event_id=? order by idx',(r['id'],)).fetchall()
        is_text = r['tex_w'] >= 128 and bool(r['tcw'] & (1<<26))
        if not vs or not near <= r['min_z'] < far:continue
        if mode in ('art','text') and is_text!=(mode=='text'):continue
        if mode=='date' and (is_text or (150<r['min_x']<164 and r['max_x']<186 and r['count']==8)):continue
        if mode in ('shell','controls'):
            if not (173<=r['min_x'] and r['max_x']<=254 and 166<=r['min_y'] and r['max_y']<=285):continue
            if (r['min_z']<.002855 and r['tex_w']==0)!=(mode=='shell'):continue
        # Cloud grid strips can cross the near plane. Identify them by their native texture.
        if r['tex_addr']==0x539000 and r['count'] in (26,32):continue
        data=np.array([tuple(v) for v in vs],dtype='<u4'); verts=data[:,:5].copy().view('<f4')
        colors=np.stack([((data[:,5]>>s)&255)/255 for s in (16,8,0,24)],axis=-1)
        tex=texture(r['tex_digest'],r['tex_w'],r['tex_h'],r['tcw']) if r['tex_w'] else None
        if mode=='wizard' and is_text and r['tex_w']==128 and r['tex_h']==128:
            tex=tex.copy()
            yy=int(round(r['min_y']));xx=int(round(r['min_x']))
            tex[max(0,247-yy):277-yy,max(0,40-xx):118-xx,3]=0
        for i in range(len(vs)-2):
            p=verts[i:i+3]; tris.append((p[:,2].mean(),p,colors[i:i+3],tex,r['tsp']))
    for _,p,colors,tex,tsp in sorted(tris,key=lambda a:a[0]):
        x,y=p[:,0],p[:,1]
        x0=max(0,int(np.ceil(x.min()-.5)));x1=min(640,int(np.floor(x.max()-.5))+1)
        y0=max(0,int(np.ceil(y.min()-.5)));y1=min(480,int(np.floor(y.max()-.5))+1)
        if x0>=x1 or y0>=y1:continue
        area=(x[1]-x[0])*(y[2]-y[0])-(y[1]-y[0])*(x[2]-x[0])
        if abs(area)<1e-7:continue
        yy,xx=np.ogrid[y0:y1,x0:x1];xx=xx+.50001; yy=yy+.50002
        b=((xx-x[0])*(y[2]-y[0])-(yy-y[0])*(x[2]-x[0]))/area
        c=((yy-y[0])*(x[1]-x[0])-(xx-x[0])*(y[1]-y[0]))/area
        a=1-b-c;mask=(a>=0)&(b>=0)&(c>=0)
        if not mask.any():continue
        weights=np.stack([a[mask],b[mask],c[mask]],axis=-1); col=weights@colors
        if tex is not None:
            uv=weights@p[:,3:5];h,w=tex.shape[:2]
            ix=np.clip((uv[:,0]*w).astype(int),0,w-1);iy=np.clip((uv[:,1]*h).astype(int),0,h-1)
            col*=tex[iy,ix]
        region=canvas[y0:y1,x0:x1];prev=region[mask]; alpha=col[:,3,None]
        region[mask]=np.concatenate((col[:,:3]*alpha,alpha),axis=1)+prev*(1-alpha)
    alpha=canvas[:,:,3:4];canvas[:,:,:3]/=np.maximum(alpha,1e-8)
    db.close()
    return Image.fromarray(np.round(canvas.clip(0,1)*255).astype('uint8'))

# Pack coincident 16x16 tiles once across controller states and localized lettering.
class Artwork:
    def __init__(self):
        self.tiles={}
        self.layers={}
    def add(self,name,image):
        data=np.asarray(image)
        refs=[]
        for y in range(0,480,16):
            for x in range(0,640,16):
                tile=data[y:y+16,x:x+16]
                if not tile[:,:,3].any():continue
                key=tile.tobytes()
                refs.append((self.tiles.setdefault(key,len(self.tiles)),(y//16)*40+x//16))
        self.layers[name]=refs
    def write(self,path):
        raw=bytearray(struct.pack('<II',len(self.tiles),len(self.layers)))
        raw.extend(b''.join(self.tiles))
        for name,refs in self.layers.items():
            raw.extend(struct.pack('<32sI',name.encode(),len(refs)))
            for tile,cell in refs:raw.extend(struct.pack('<HH',tile,cell))
        cabinet=ctypes.windll.cabinet
        encoder=ctypes.c_void_p()
        if not cabinet.CreateCompressor(5,None,ctypes.byref(encoder)):raise OSError('CreateCompressor')
        try:
            src=bytes(raw); required=ctypes.c_size_t()
            cabinet.Compress(encoder,src,len(src),None,0,ctypes.byref(required))
            dest=ctypes.create_string_buffer(required.value)
            if not cabinet.Compress(encoder,src,len(src),dest,len(dest),ctypes.byref(required)):raise OSError('Compress')
            path.write_bytes(struct.pack('<I',len(raw))+dest.raw[:required.value])
        finally:cabinet.CloseCompressor(encoder)
        print(f'{len(self.layers)} layers, {len(self.tiles)} unique tiles, {path.stat().st_size:,} bytes')

def clear(im,box):im.paste((0,0,0,0),box)
def region(im,box):
    out=Image.new('RGBA',im.size);out.paste(im.crop(box),box);return out

def export(folder,out,locales,rom):
    art=Artwork()
    @lru_cache(20)
    def read(name,mode='art',near=.001,far=1):
        return bake(folder/(name+'-draw.sqlite'),mode,near,far)
    # The BIOS puts modal dialogs in front of the menu's projected geometry.
    def body(key,source,near=.001,far=1):
        art.add(key,read(source,'art',near,far))
    for i,n in enumerate(('musicback','musicprev','musicstop','music','musicnext','musicrepeat')):
        im=read(n).copy();im.alpha_composite(read(n,'text'));art.add('music'+str(i),im)
    for i,n in enumerate(('cards','cards2','cardsback')):body('cards'+str(i),n)
    for i,n in enumerate(('contents','contentsback')):body('contents'+str(i),n)
    for i,n in enumerate(('settings','setdate','setsound','setauto','setadjust','setleft')):
        body('gsettings'+str(i),n)
    body('play','play')
    # Strip captured focus colour from the button centres. Focus is animated at runtime.
    for key,n,lo,hi in [('lang','language',.00295,1),('date','date',.00295,1),
            ('sound','sound',.00295,1),('auto','auto',.00295,1),('adjust','adjust',.00295,1),
            ('done','adjustresult',.003,1),('all','all2',.00295,1),('reset','reset',.00295,1)]:
        im=read(n,'art',lo,hi).copy();p=np.array(im)
        if key=='date':p=np.array(read(n,'date',lo,hi))
        yellow=(p[:,:,0]>70)&(p[:,:,1]>65)&(p[:,:,2]<18)&(abs(p[:,:,0].astype(int)-p[:,:,1])<35)
        box={'lang':(230,105,289,414),'date':(382,235,447,356),'sound':(248,170,307,364),
             'auto':(192,180,246,363),'adjust':(382,235,447,356),'done':(275,265,365,334),
             'all':(93,147,154,335),'reset':(254,174,304,292),'icons':(145,319,211,418),
             'colours':(145,319,211,418),'format':(303,189,354,300)}[key]
        mask=np.zeros(yellow.shape,bool);x,y,X,Y=box;mask[y:Y,x:X]=yellow[y:Y,x:X]
        p[mask,0]=0;p[mask,1]=np.minimum(p[mask,1],108);art.add(key,Image.fromarray(p))
    for slot,source in enumerate(('cards','cards2')):
        art.add('cardid'+str(slot),region(read(source,'text'),(82,125,152,156)))
    for slot,source in enumerate(('contents','contents2')):
        art.add('deviceid'+str(slot),region(read(source,'text'),(40,247,118,277)))
    for key,mode in [('shell','shell'),('cardbuttons','controls')]:
        im=read('resetresult',mode).crop((174,167,253,284))
        if mode=='shell':
            pix=np.array(im);pix[:,:,:3]=np.minimum(pix[:,:,:3].astype(float)*255/184,255).astype('uint8')
            im=Image.fromarray(pix)
        part=Image.new('RGBA',(640,480));part.paste(im,(0,0));art.add(key,part)
    # Separate the selected row from its language and value, so every combination is possible.
    for lang,prefix in enumerate(locales):
        loc=str(lang)
        src=lambda suffix:prefix+'_'+suffix
        im=read(src('settings'),'text').copy()
        clear(im,(253,126,635,340));art.add('settings'+loc,im)
        for key,dialog,top,target in [('stereo','sound',189,224),('mono','sound',242,224),
                                     ('on','auto',202,302),('off','auto',254,302)]:
            word=read(src(dialog),'text',.00295,1).crop((100,top,560,top+47))
            layer=Image.new('RGBA',im.size)
            if word.getbbox():layer.paste(word.crop(word.getbbox()),(266,target))
            art.add(key+loc,layer)
        for key,n,lo,hi in [('play','play',.00295,1),('cards','cards',.001,1),('contents','contents',.001,1),
                ('date','date',.00295,1),('adjust','adjust',.00295,1),('done','adjusted',.003,1),
                ('all','all',.00295,1),('reset','reset',.00295,1),('home','home',.001,1)]:
            im=read(src(n),'text',lo,hi).copy()
            if key=='date':clear(im,(143,278,383,310))
            if key=='adjust':clear(im,(140,285,387,326))
            if key=='home':clear(im,(0,0,640,70))
            if key=='cards':clear(im,(82,125,152,156))
            if key=='contents':clear(im,(40,247,118,277))
            art.add('t'+key+loc,im)
        # The reset question replaces the browser's top message.
        art.add('question'+loc,region(read(src('reset'),'text',.001,.00295),(112,20,624,138)))
        # Each highlighted option has its own explanatory text in each BIOS language.
        for dialog,count in [('lang',7),('sound',3),('auto',3)]:
            for i in range(count):
                art.add(dialog+'choice'+str(lang*count+i),read(f'H{lang}_{dialog}{i}','text',.00295,1))
        for key in ('icons','colours','format'):
            n='colors' if lang==1 and key=='colours' else f'H{lang}_{key}';art.add(key+loc,read(n,'wizard'))
            label=region(read(n,'text',.002855,1),(155,317,281,415) if key!='format' else (323,240,440,353))
            art.add(key+'labels'+loc,label)
    # The first 16 native picker cells match this bank bit for bit, in display order.
    raw=rom.read_bytes()[0x17f1d0:0x17f1d0+124*128]
    if len(raw)!=124*128:raise ValueError('Missing VMU icon bank')
    lcd=np.unpackbits(np.frombuffer(raw,np.uint8)).reshape(124,32,32)
    for i,mask in enumerate(lcd):
        pixels=np.zeros((32,32,4),np.uint8);pixels[:,:,:3]=(34,34,85);pixels[:,:,3]=mask*255
        sprite=Image.new('RGBA',(640,480));sprite.paste(Image.fromarray(pixels),(0,0))
        art.add('icon'+str(i),sprite)
    art.write(out)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rom',type=Path);parser.add_argument('captures',type=Path);parser.add_argument('output',type=Path)
    parser.add_argument('locales',nargs=6,metavar='PREFIX',help='Japanese, English, German, French, Spanish, Italian capture prefixes')
    args=parser.parse_args();export(args.captures,args.output,args.locales,args.rom)
