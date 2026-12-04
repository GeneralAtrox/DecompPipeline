"""CD control spheres and their curved, raised enamel emblems."""
import math

import bpy
import numpy as np

from hud_glyphs import ab_arrows, glyph, planet_signal

RADIUS = 16
NAMES = ('System','Eject','Display','Previous','Play pause','Next','Repeat','Stop',
         'Music','Program','Radio','Advance','Clock','Cards','Loop','A B repeat')


def emblem_fit(hud,index):
    """Register the modeled face to the dark enamel in its original 32x32 tile."""
    offset=(0x12a04 if index<8 else 0x13a24)+(index%8)*0x204
    packed=np.frombuffer(hud,np.uint8,512,offset)
    pixels=np.stack((packed>>4,packed&15),axis=-1).reshape(32,32)
    if index in (13,15):
        # Trace the boundary between dark enamel and the keyline. Interpolate
        # coverage only during meshing; the result has raised faces and open holes.
        lut=np.frombuffer(hud,'>u2',16,0xe0).astype(int)
        green=(lut>>5)&31
        coverage=np.clip((24-green)/16,0,1)[pixels]*(pixels!=0)
        return coverage
    # The first two symbols have a dark-first palette. The other two
    # palettes put the dark enamel after the bright rim and bevel entries.
    mask=(pixels>0)&(pixels<=2) if index<2 else pixels>=(11 if index<8 else 12)
    row,col=np.nonzero(mask)
    low=np.array([col.min()-16,15-row.max()])
    high=np.array([col.max()-15,16-row.min()])
    coords=np.linspace(-15,15,241)
    x,y=np.meshgrid(coords,coords)
    inside=glyph(index,x,y)<=0
    lo=np.array([x[inside].min(),y[inside].min()])
    hi=np.array([x[inside].max(),y[inside].max()])
    scale=(high-low)/(hi-lo)
    if index==10:
        scale[:]=min(scale)  # Keep the centre dot circular.
    return scale,(high+low-(hi+lo)*scale)/2


def emblem(index,body,ink,fit,*,outline=False,signal=False):
    # Clip a fine triangular grid to the vector outline, then project it onto
    # the sphere. Radial relief tapers into the perimeter to form a bevel.
    coords=np.linspace(-16,16,129)
    x,y=np.meshgrid(coords,coords)
    if isinstance(fit,np.ndarray):
        # Reconstruct the contour on the quarter-unit mesh. Separable weights
        # preserve the card edges and counters inside A and B.
        centres=np.arange(32)-15.5
        kernel=np.exp(-.5*((coords[:,None]-centres)/.52)**2)
        kernel/=kernel.sum(axis=1,keepdims=True)
        if index==15:
            letters=np.zeros_like(fit)
            letters[14:20,9:23]=fit[14:20,9:23]
            coverage=kernel@letters[::-1]@kernel.T
            distance=np.minimum((.5-coverage)*1.4,ab_arrows(x,y))
        else:
            coverage=kernel@fit[::-1]@kernel.T
            distance=(.5-coverage)*1.4
    else:
        scale,offset=fit
        u,v=(x-offset[0])/scale[0],(y-offset[1])/scale[1]
        distance=planet_signal(u,v) if signal else glyph(index,u,v)
    panel_back=index==9 and outline
    if panel_back:
        # A continuous flat-colour backing shows through all three hollow squares.
        dx,dy=np.abs(u)-9.5,np.abs(v)-7.5
        distance=np.maximum(dx,dy)
    elif outline:
        # Half a PAL unit gives a two-pixel keyline at the 4x HD menu scale.
        # Clip both sides of the band so the holes in each glyph are outlined too.
        gy,gx=np.gradient(distance,coords,coords)
        # Ellipse outlines use an implicit field; normalize its slope before
        # offsetting so a narrow oval does not grow long spikes at its tips.
        distance=distance/np.maximum(.1,np.hypot(gx,gy))
        distance=np.maximum(-distance,distance-.50)
    verts=[]; faces=[]; lookup={}
    def vertex(p):
        px,py,d=p
        key=(round(px,5),round(py,5))
        if key not in lookup:
            relief=(.14+.07*min(1,max(0,-d/.15)) if outline else
                    .14+.49*min(1,max(0,-d/.46)))
            if panel_back: relief=.065
            if signal: relief=.635+.08*min(1,max(0,-d/.22))
            # Raise the enamel along the viewing axis to retain its registered silhouette.
            pz=math.sqrt((RADIUS+relief)**2-px*px-py*py)
            lookup[key]=len(verts);verts.append((px,py,pz))
        return lookup[key]
    for j,i in zip(*np.where(np.minimum.reduce((distance[:-1,:-1],distance[1:,:-1],
                                                 distance[1:,1:],distance[:-1,1:]))<0)):
        corners=[(float(x[a,b]),float(y[a,b]),float(distance[a,b])) for a,b in
                 [(j,i),(j,i+1),(j+1,i+1),(j+1,i)]]
        for tri in ((0,1,2),(0,2,3)):
            clipped=[]
            for a,b in zip(tri,(tri[1],tri[2],tri[0])):
                p,q=corners[a],corners[b]
                if p[2]<0: clipped.append(p)
                if (p[2]<0)!=(q[2]<0):
                    t=p[2]/(p[2]-q[2])
                    clipped.append((p[0]+t*(q[0]-p[0]),p[1]+t*(q[1]-p[1]),0))
            ids=tuple(dict.fromkeys(vertex(p) for p in clipped))
            if len(ids)>=3: faces.append(ids)
    mesh=bpy.data.meshes.new(NAMES[index]+' enamel'); mesh.from_pydata(verts,[],faces)
    suffix=' signal inlay' if signal else ' white outline' if outline else ' raised emblem'
    obj=bpy.data.objects.new(NAMES[index]+suffix,mesh);bpy.context.collection.objects.link(obj)
    obj.parent=body;mesh.materials.append(ink)
    mesh.update()
    for p in mesh.polygons: p.use_smooth=True
    mod=obj.modifiers.new('Enamel side wall','SOLIDIFY');mod.thickness=.22
    if outline or signal: return
    # Keep the face dark and pick up a thin silver glint on the lit bevel.
    radial=np.array(verts)
    radial/=np.linalg.norm(radial,axis=1)[:,None]
    normals=np.array([v.normal[:] for v in mesh.vertices])
    glint=np.clip((normals-radial) @ np.array([-.65,.70,.30]),0,1)
    face=[.12,.16,.035] if index>=8 else ([.16,.115,.12] if index==0 else [.11,.14,.17])
    rgb=np.array(face)+glint[:,None]*np.array([.66,.67,.64])
    paint=mesh.color_attributes.new(name='Finish',type='BYTE_COLOR',domain='POINT')
    paint.data.foreach_set('color_srgb',np.column_stack((rgb,np.ones(len(rgb)))).astype('f').ravel())


GLOBE_LATITUDES=(-1.015,-.263,.364,.992)
GLOBE_TILT=.198


def globe_shadow(normals,phase):
    # Sample the band footprint towards the light to cast a short soft shadow.
    toward_light=np.array([-.55,.72,.25])
    n=normals+.047*toward_light
    n/=np.linalg.norm(n,axis=1)[:,None]
    x,y,z=n.T
    lat=np.arcsin(np.clip(y*math.cos(GLOBE_TILT)+z*math.sin(GLOBE_TILT),-1,1))
    lon=np.arctan2(x,z*math.cos(GLOBE_TILT)-y*math.sin(GLOBE_TILT))
    dl=abs((lon-.146-phase*math.pi/18+math.pi/6)%(math.pi/3)-math.pi/6)
    c=np.cos(lat)
    meridian=dl*c-np.minimum(.40*c,.094)
    parallel=np.min(abs(lat[:,None]-GLOBE_LATITUDES),axis=1)-.059
    distance=np.minimum(meridian,parallel)
    return 1-.24*np.clip(.60-distance/.046,0,1)


def globe_grid(body,phase,mat):
    # Surface bands narrow in projection as they turn around the sphere.
    # The meridians are about 2.8 PAL units wide at the equator, the parallels 1.3.
    verts=[];faces=[]; profiles=[]
    def band(lons,lats,height):
        lons,lats=np.broadcast_arrays(lons,lats)
        r=RADIUS+height
        xyz=np.stack((RADIUS*np.cos(lats)*np.sin(lons),RADIUS*np.sin(lats),
                      r*np.cos(lats)*np.cos(lons)),axis=-1)
        offset=len(verts);verts.extend(xyz.reshape(-1,3))
        profiles.extend(np.broadcast_to((height/height.max()).clip(0,1),lons.shape).ravel())
        for j in range(xyz.shape[0]-1):
            for i in range(xyz.shape[1]-1):
                k=offset+j*xyz.shape[1]+i
                faces.append((k,k+1,k+1+xyz.shape[1],k+xyz.shape[1]))
    width=np.linspace(-1,1,9)
    relief=.05+.27*(1-width**2)
    latitudes=np.linspace(-math.pi/2,math.pi/2,97)[:,None]
    half_width=np.minimum(.40,.094/np.maximum(.01,np.cos(latitudes)))
    for lon in np.arange(6)*math.pi/3+.146+phase*math.pi/18:
        band(lon+half_width*width,latitudes,relief)
    for lat in GLOBE_LATITUDES:
        band(np.linspace(-math.pi,math.pi,129),lat+.059*width[:,None],.8*relief[:,None])
    mesh=bpy.data.meshes.new('Globe latitude and longitude bands')
    mesh.from_pydata(verts,[],faces);mesh.update()
    for poly in mesh.polygons:poly.use_smooth=True
    obj=bpy.data.objects.new('Globe grid',mesh);bpy.context.collection.objects.link(obj)
    obj.parent=body;obj.rotation_euler.x=GLOBE_TILT;mesh.materials.append(mat)
    # Light the moving bands in screen space from the same stationary
    # reflections as the metal underneath. Include the band's small axial tilt.
    xyz=np.array(verts);xyz/=np.linalg.norm(xyz,axis=1)[:,None]
    y,z=xyz[:,1].copy(),xyz[:,2].copy()
    xyz[:,1]=y*math.cos(GLOBE_TILT)-z*math.sin(GLOBE_TILT)
    xyz[:,2]=y*math.sin(GLOBE_TILT)+z*math.cos(GLOBE_TILT)
    enamel=globe_enamel(xyz)
    bevel=np.asarray(profiles)[:,None]
    # Use the strip normals to catch light along the raised, upper-left edge.
    normals=np.array([v.normal[:] for v in mesh.vertices])
    sphere=np.array(verts);sphere/=np.linalg.norm(sphere,axis=1)[:,None]
    edge_light=(normals-sphere)@np.array([-.53,.65,.54])
    paint_mesh(mesh,np.clip(.30*edge_light[:,None]+enamel*(.76+.24*bevel)+.045*bevel**4*xyz[:,2:3].clip(0,1),0,1))




# Curved reflections measured across the PAL finishes in sphere-normal space.
RIM_LIGHTS = (
    (-0.38, 0.396, 0.836, 0.228, 0.123),
    (-0.48, -0.049, 0.876, 0.805, 0.064),
    (0.299, -0.721, 0.626, 0.303, 0.189),
)
FACE_LIGHTS = (
    (-0.265, 0.267, 0.148, 0.15, 0.613, 1.019),
    (0.186, 0.159, 0.202, 0.526, 0.445, -0.028),
    (-0.161, -0.367, 0.139, 0.385, 0.015, 0.015),
    (-0.511, -0.03, 0.084, 0.42, 0.449, 0.744),
    (0.18, 0.85, 0.395, 0.743, -1.443, -2.271),
    (0.406, -0.592, 0.108, 0.184, 1.5, -2.8),
)
# Each row weights the same lighting features for a different finish.
FINISH_WEIGHTS = (
    ((80, 83, 55), (143, 111, 36), (47, 76, 138), (-19, -15, 8), (13, 16, 19), (7, 8, 10), (41, 38, 28), (52, 50, 50), (-8, -10, -22), (4, 5, 8), (-14, -14, -10), (-13, -14, -16), (-40, -40, -3), (31, 37, 85), (58, 62, 76), (44, 51, 91), (-19, -17, -13), (28, 33, 62)),
    ((43, 85, 105), (-27, 26, 68), (244, 166, 104), (0, -1, 2), (39, 35, 11), (7, 4, -3), (30, 21, 23), (46, 42, 35), (-16, -12, -10), (35, 32, 29), (-8, -15, -20), (-7, -4, 0), (-47, -42, -45), (50, 37, 37), (19, 12, 6), (51, 29, 15), (-68, -43, -38), (39, 37, 32)),
    ((66, 113, 135), (-59, -20, 18), (233, 164, 111), (4, -3, -12), (63, 55, 38), (-10, -15, -21), (18, 14, 21), (43, 41, 38), (-19, -15, -8), (33, 32, 29), (-5, -11, -16), (1, 1, -2), (3, -17, -29), (14, 18, 22), (12, 10, 9), (33, 20, 14), (-47, -33, -25), (31, 32, 30)),
    ((54, 85, 77), (39, 129, 72), (141, 52, 120), (-8, -4, -18), (26, 7, 24), (11, 5, 10), (32, 38, 39), (51, 47, 50), (-16, -15, -4), (6, 6, 6), (-11, -14, -16), (-18, -11, -16), (-7, -39, -38), (84, 34, 49), (73, 62, 70), (87, 48, 55), (-13, -18, -12), (34, 54, 10)),
    ((57, 105, 43), (-21, 68, -27), (233, 104, 244), (-4, 2, 0), (49, 11, 39), (8, -3, 7), (23, 23, 30), (48, 35, 46), (-15, -10, -16), (36, 29, 35), (-10, -20, -9), (-7, 0, -7), (-46, -45, -47), (43, 37, 50), (19, 6, 19), (47, 15, 51), (-56, -38, -68), (39, 32, 39)),
    ((82, 135, 66), (-59, 18, -59), (223, 111, 233), (2, -12, 4), (67, 38, 63), (-10, -21, -10), (12, 21, 18), (42, 38, 43), (-20, -8, -19), (34, 29, 33), (-7, -16, -5), (2, -2, 1), (-1, -29, 3), (15, 22, 14), (12, 9, 12), (27, 14, 33), (-42, -25, -47), (34, 30, 31)),
    ((78, 78, 78), (16, 15, 15), (72, 72, 72), (-11, -12, -12), (18, 17, 17), (-5, -5, -5), (17, 17, 17), (43, 43, 43), (-7, -7, -7), (12, 12, 12), (-12, -12, -12), (-7, -7, -7), (53, 53, 53), (113, 114, 114), (48, 50, 50), (72, 73, 73), (-55, -56, -56), (32, 32, 32)),
    ((72, 81, 99), (83, 85, 78), (38, 39, 41), (-15, -16, -18), (20, 18, 0), (5, 0, -9), (3, 3, -2), (31, 29, 27), (4, 4, 8), (-5, -6, -9), (-4, -4, -6), (-2, -1, -2), (10, 7, -1), (88, 85, 74), (29, 28, 26), (20, 15, 11), (-47, -42, -29), (26, 27, 34)),
)


def marble_shading(normals,row):
    x,y,z=normals.T
    direct=np.maximum(0,-.23*x+.35*y+.907*z)
    bounce=np.exp(-((y+.778-.229*x-.445*x*x)/.102)**2)
    rim=np.exp(-((z-.24)/.13)**2)*(.4+.6*np.clip(.5*y-.7*x,0,1))
    lights=[np.ones_like(x),direct,direct**3,bounce,rim,x,y,x*y,x*x-y*y]
    for nx,ny,nz,level,width in RIM_LIGHTS:
        lights.append(np.exp(-((nx*x+ny*y+nz*z-level)/width)**2))
    for cx,cy,width,height,slope,bend in FACE_LIGHTS:
        dy=y-cy
        lights.append(np.exp(-((x-cx-slope*dy-bend*dy*dy)/width)**2-(dy/height)**2))
    rgb=np.column_stack(lights)@FINISH_WEIGHTS[row]
    if row==7:
        # Dark reflected arcs bound the brighter strip on the globe.
        wide=np.exp(-((-.379*x+.163*y+.911*z-.617)/.075)**2)
        narrow=np.exp(-((-.341*x+.276*y+.899*z-.896)/.035)**2)
        rgb+=(.12*(rgb.mean(axis=1)-140)-3-11*wide-24*narrow)[:,None]
    return np.clip(rgb/255,0,1)


def globe_enamel(normals):
    x,y,z=normals.T
    cyan=np.clip((x+.30)/.65,0,1)
    silver=marble_shading(normals,7).mean(axis=1)
    shine=np.clip((silver-.42)/.45,0,1)**2
    weights=np.column_stack((np.ones_like(x),cyan,z,y,silver,shine,cyan*shine,x))
    rgb=weights@np.array(((16, 119, 4), (39, -6, 158), (-66, 41, -15), (-11, -19, -10), (110, 112, 96), (26, -16, -22), (8, -23, 24), (2, -6, -22)))
    return np.clip(rgb/255,0,1)


def paint_mesh(mesh,color):
    attr=mesh.color_attributes.get('Finish')
    if attr is None:
        attr=mesh.color_attributes.new(name='Finish',type='BYTE_COLOR',domain='POINT')
    attr.data.foreach_set('color_srgb',np.column_stack((color,np.ones(len(color)))).astype('f').ravel())


def build_orbs(screen,material,finish,hud):
    ink=finish.copy(); ink.name='Beveled graphite enamel'
    ink.node_tree.nodes['Principled BSDF'].inputs['Metallic'].default_value=.45
    white=material('White enamel outline',(.94,.94,.94))
    panel=white.copy();panel.name='Program panel - plain ivory'
    emission=panel.node_tree.nodes.new('ShaderNodeEmission')
    emission.inputs['Color'].default_value=(.84,.93,.83,1)
    panel.node_tree.links.new(emission.outputs[0],panel.node_tree.nodes['Material Output'].inputs['Surface'])
    grid=finish.copy();grid.name='Globe reflected green and cyan enamel'
    bodies=[]
    for cell in range(22):
        i=cell%8 if cell<16 else 8
        x,y=129+37*(i%3),145+34*(i//3)
        bpy.ops.mesh.primitive_uv_sphere_add(segments=160 if cell>=16 else 96,ring_count=128 if cell>=16 else 64,radius=RADIUS,location=screen(x,y,20))
        body=bpy.context.object
        body.name='Orb - '+(NAMES[cell] if cell<16 else 'Globe phase '+str(cell-16))
        bodies.append(body); mesh=body.data
        for p in mesh.polygons:p.use_smooth=True
        xyz=np.array([v.co[:] for v in mesh.vertices])/RADIUS
        row=(i//3 if cell<8 else (6 if cell==15 else 3+i//3)) if cell<16 else 7
        color=marble_shading(xyz,row)
        if cell==15: grey_finish=color
        if cell>=16: color*=globe_shadow(xyz,cell-16)[:,None]
        paint_mesh(mesh,color)
        mesh.materials.append(finish)
        if cell<16:
            fit=emblem_fit(hud,cell)
            emblem(cell,body,ink,fit)
            emblem(cell,body,panel if cell==9 else white,fit,outline=True)
            if cell==0: emblem(cell,body,white,fit,signal=True)
        else: globe_grid(body,cell-16,grid)
    # PAL substitutes a dedicated graphite sphere behind the advanced symbols.
    # Reuse the enamel meshes so the mark retains its own colour and relief.
    for source in bodies[8:15]:
        body=source.copy();body.data=source.data.copy();body.name=source.name+' - clear settings'
        bpy.context.collection.objects.link(body)
        paint_mesh(body.data,grey_finish)
        for child in source.children:
            mark=child.copy();bpy.context.collection.objects.link(mark);mark.parent=body
        bodies.append(body)
    return bodies
