"""Signed distances of the raised CD control symbols."""
import math
import numpy as np

def path_distance(path,u,v):
    near=np.full(u.shape,np.inf); inside=np.zeros(u.shape,bool)
    for (ax,ay),(bx,by) in zip(path,np.roll(path,-1,axis=0)):
        dx,dy=bx-ax,by-ay
        t=np.clip(((u-ax)*dx+(v-ay)*dy)/(dx*dx+dy*dy),0,1)
        near=np.minimum(near,(u-ax-t*dx)**2+(v-ay-t*dy)**2)
        if dy:
            inside^=((ay>v)!=(by>v)) & (u<ax+(v-ay)*dx/dy)
    return np.where(inside,-1,1)*np.sqrt(near)


def repeat_arrows(x,y):
    """Two curved arrows, in the 32-unit front elevation of the PAL symbol."""
    # Follow the outside of the right arc into its left-facing head, then
    # return along the inside edge to the narrow tail beside the other head.
    def cubic(a,b,c,d):
        t=np.linspace(0,1,19)[:,None]
        return (1-t)**3*a+3*t*(1-t)**2*b+3*t*t*(1-t)*c+t**3*d
    pts=np.asarray([(16.6,26.4),(21.5,25.3),(24.7,21.8),(24.7,17.45),
                    (24.7,12.4),(21.15,9.0),(16.65,8.6),(16.65,6.5),
                    (12.55,10.1),(16.65,13.9),(16.65,11.55),
                    (20.0,11.9),(22.05,14.3),(22.05,17.55),
                    (22.05,21.2),(17.25,23.1),(16.6,26.4)])
    path=np.vstack((cubic(*pts[:4]),cubic(*pts[3:7])[1:],pts[7:11],
                    cubic(*pts[10:14])[1:],cubic(*pts[13:17])[1:-1]))
    u,v=15.5+1.035*x,15.5-1.035*y
    return np.minimum(path_distance(path,u,v),path_distance(path,28.9-u,35.1-v))


def ab_arrows(x,y):
    """Mirror one circular shaft and pointed head about the lettering."""
    # The two radii give the shaft a constant width. The different tail angles
    # cut its end on the diagonal before the opposite arrowhead.
    def arc(radius,start,end):
        angles=np.radians(np.linspace(start,end,81))
        return radius*np.column_stack((np.cos(angles),np.sin(angles)))
    path=np.vstack((arc(12.1,75,-75),arc(9.25,-77,75),
                    [(2.7,7.25),(-1.0,10.55),(3.2,12.95)]))
    y=y+1
    return np.minimum(path_distance(path,x,y),path_distance(path,-x,-y))


def glyph(index,x,y):
    """Signed outline distances in PAL design units, with Y pointing up."""
    def line(ax,ay,bx,by,r):
        dx,dy=bx-ax,by-ay
        t=np.clip(((x-ax)*dx+(y-ay)*dy)/(dx*dx+dy*dy),0,1)
        return np.hypot(x-ax-t*dx,y-ay-t*dy)-r
    def box(cx,cy,w,h):
        dx,dy=np.abs(x-cx)-w/2,np.abs(y-cy)-h/2
        return np.hypot(np.maximum(dx,0),np.maximum(dy,0))+np.minimum(np.maximum(dx,dy),0)
    def oval(cx,cy,rx,ry):
        return (np.hypot((x-cx)/rx,(y-cy)/ry)-1)*min(rx,ry)
    def frame(cx,cy,w,h,b):
        return np.maximum(box(cx,cy,w,h),-box(cx,cy,w-2*b,h-2*b))
    def tri(a,b,c):
        edges=[]
        for (ax,ay),(bx,by) in ((a,b),(b,c),(c,a)):
            edges.append(((x-ax)*(by-ay)-(y-ay)*(bx-ax))/math.hypot(bx-ax,by-ay))
        return np.minimum(np.maximum.reduce(edges),np.maximum.reduce([-e for e in edges]))
    def arrow(cx,sgn):
        return tri((cx+sgn*3.4,0),(cx-sgn*3.4,6),(cx-sgn*3.4,-6))
    if index==0:
        # The orbit crosses a solid disc; only the two ends show daylight.
        a,b=.75*x+.66144*y,.75*y-.66144*x
        orbit=((abs(a/14.35)**2.6+abs(b/5.1)**2.6)**(1/2.6)-1)*5.1
        openings=np.minimum(np.hypot(a-10.2,b),np.hypot(a+10.2,b))-2.15
        pieces=[np.maximum(np.minimum(np.hypot(x,y)-8.75,orbit),-openings)]
    elif index==1:
        # The arrow has a short stem. The two bars below it have equal
        # widths but different heights, with three clear units between fills.
        x,y=x*1.035,y*1.035
        pieces=[tri((-9.5,.9),(9.5,.9),(0,10.4)),box(0,.4,10,2.8),
                box(0,-5,10,2),box(0,-9.5,10,1)]
    elif index==2:
        # The rays have flat ends and a clear centre. The vertical strokes
        # are one unit longer than the horizontal and diagonal strokes.
        x,y=1.035*x-1,1.035*y
        pieces=[]
        for n in range(8):
            angle=n*math.pi/4
            along=x*math.cos(angle)+y*math.sin(angle)
            across=y*math.cos(angle)-x*math.sin(angle)
            length=6 if n%4==2 else 5
            pieces.append(np.maximum(abs(along-(5+length/2))-length/2,abs(across)-1))
    elif index in (3,5):
        s=1 if index==5 else -1
        pieces=[arrow(-6*s,s),arrow(1.6*s,s),box(8*s,0,2.8,12)]
    elif index==4:
        pieces=[arrow(-5,1),box(2.5,0,2.5,12),box(7,0,2.5,12)]
    elif index==6: return repeat_arrows(x,y)
    elif index==7: pieces=[box(0,0,10,10)]
    elif index==8:
        pieces=[oval(-6,-5,3.3,2.4),oval(4,-3,3.3,2.4),box(-3.7,.6,1.8,12),
                box(6.2,2,1.8,12),line(-3.7,6.1,6.2,8.2,1.25)]
    elif index==9:
        pieces=[frame(0,0,18,14,1.4)]
        for i in range(6):
            cx=(i%3-1)*5;cy=3 if i<3 else -3
            pieces.append(box(cx,cy,3.8,3.8) if i in (1,2,3) else frame(cx,cy,3.8,3.8,.9))
    elif index==10:
        pieces=[np.hypot(x,y)-1.85]
        for radius,angle,width in ((5.0,39,1.0),(9.8,37,1.15)):
            t=np.clip(np.arctan2(y,abs(x)),-math.radians(angle),math.radians(angle))
            pieces.append(np.hypot(abs(x)-radius*np.cos(t),y-radius*np.sin(t))-width)
    elif index==11: pieces=[box(-9,0,1.5,9),box(-5,0,2.6,9),box(0,0,4.5,9),
                             tri((1,8),(10,0),(1,-8))]
    elif index==12:
        # Cut the face out of one solid disc. The long hand meets the rim.
        hands=np.minimum(box(0,5,2,12),box(2.5,0,7,2))
        radius=np.hypot(x,y)
        return np.maximum(radius-10,np.minimum(7.85-radius,hands))
    elif index==14:
        # The C is a rounded outer shell with a smaller rounded opening.
        outer=box(0,0,6,8)-5
        inner=box(0,.2,2,9)-2.35
        c=np.maximum.reduce((outer,-inner,-box(6,0,9,4)))
        # Three straight breaks separate the lower strokes.
        return np.maximum.reduce((c,.65-abs(y-.55),.67-abs(y+4.55),.65-abs(y+7.45)))
    else: raise ValueError(index)
    return np.minimum.reduce(pieces)


def planet_signal(x,y):
    # Two arcs in each quadrant, centred on the dot, with rounded stroke ends.
    marks=[np.hypot(x,y)-.54]
    for side in (1,-1):
        u,v=side*x,side*y
        angle=np.clip(np.arctan2(v,u),math.radians(-4),math.radians(94))
        for r in (3.0,5.25):
            marks.append(np.hypot(u-r*np.cos(angle),v-r*np.sin(angle))-.46)
    return np.minimum.reduce(marks)
