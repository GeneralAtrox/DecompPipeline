"""Reconstruct the PAL cockpit as solids in the front camera's pixel coordinate system."""
from pathlib import Path
import math
import sys

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'capture'))
from prepare_pal import unpack
from hud_orbs import build_orbs
from hud_materials import finish as procedural_finish


def rgba(words):
    return np.stack([((words >> shift) & 31) * 8 for shift in (0, 5, 10)]
                    + [255 * (words != 0)], axis=-1).astype(np.uint8)


def direct(block, offset, w, h):
    return rgba(np.frombuffer(block, '>u2', w*h, offset).reshape(h, w))


def indexed(block, offset, w, h, lut):
    data = np.frombuffer(block, 'u1', w*h//2, offset)
    ids = np.stack([data >> 4, data & 15], axis=1).reshape(h, w)
    colors = rgba(np.frombuffer(block, '>u2', 16, lut) | 0x8000)[ids]
    colors[:,:,3] = (ids != 0) * 255
    return colors


def screen(x, y, z):
    return (x-165, 128-y, z)


def painted_finish():
    mat = bpy.data.materials.new("Measured enamel and metal finish")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    bs = nodes.get('Principled BSDF')
    attr = nodes.new('ShaderNodeVertexColor')
    attr.layer_name = 'Finish'
    for socket in ('Base Color', 'Emission Color'):
        mat.node_tree.links.new(attr.outputs['Color'], bs.inputs[socket])
    bs.inputs['Emission Strength'].default_value = .96
    bs.inputs['Roughness'].default_value = .32
    bs.inputs['Metallic'].default_value = .45
    return mat


def material(name, rgb):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*rgb, 1)
    mat.use_nodes = True
    bs = mat.node_tree.nodes.get('Principled BSDF')
    bs.inputs['Base Color'].default_value = (*rgb,1)
    bs.inputs['Emission Color'].default_value = (*rgb,1)
    bs.inputs['Emission Strength'].default_value = .98
    return mat


def make_mesh(name, verts, faces, finish):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    mesh.materials.append(finish)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def shell(name, art, mask, origin, finish, axis, step, radius, depth, shape, paint=True):
    """Loft closed elliptical sections along the measured contour. The upper
    and lower arcs share an outline but have distinct depth and finish."""
    field = mask if axis == 'y' else mask.T
    strips = np.flatnonzero(field.any(axis=1))
    edge0 = np.array([np.flatnonzero(field[i])[0] for i in strips], float)
    edge1 = np.array([np.flatnonzero(field[i])[-1]+1 for i in strips], float)
    def smooth(edge):
        return np.convolve(np.pad(edge, (2,2), mode='edge'), [1/9,2/9,3/9,2/9,1/9], 'valid')
    edge0, edge1 = smooth(edge0), smooth(edge1)
    if name.startswith('Cockpit'):
        # A shallow parabola fits the centre of the rear silhouette to within
        # one PAL pixel and removes the stair steps from its HD mesh.
        offset=strips+.5-mask.shape[1]/2
        blend=np.clip((76-np.abs(offset))/12,0,1)
        blend=blend*blend*(3-2*blend)
        edge0+=blend*(36.61-.001391*offset**2-edge0)
    first, last = strips[0], strips[-1]+1
    coords = np.linspace(first, last, math.ceil((last-first)/step)+1)
    verts, faces, colors = [], [], []
    sample_mask = mask
    sy,sx = np.where(sample_mask)
    segments = 192 if name.startswith('Cockpit') else 96
    angles = 2*np.pi*np.arange(segments)/segments
    for along in coords:
        lo,hi = [np.interp(along, strips+.5, edge) for edge in (edge0,edge1)]
        mid, half = (lo+hi)*.5, (hi-lo)*.5
        if axis=='y':
            half *= min(1,math.sqrt(max(.001,along-first)),math.sqrt(max(.001,last-along)))
        across = mid + half*np.cos(angles)
        xx, yy = (across, np.full(segments,along)) if axis=='y' else (np.full(segments,along),across)
        for k,(x,y,s) in enumerate(zip(xx,yy,np.sin(angles))):
            base, rise = shape(x,y,half,along)
            z = base + (rise if s>=0 else depth)*s
            verts.append(screen(origin[0]+x,origin[1]+y,z))
            if not paint: continue
            # A few neighboring native samples determine each vertex finish.
            # Undersides use a darker finish. There are no image-mapped faces.
            ix,iy = int(x),int(y)
            x0,x1 = max(0,ix-radius),min(art.shape[1],ix+radius+1)
            y0,y1 = max(0,iy-radius),min(art.shape[0],iy+radius+1)
            ys,xs = np.where(sample_mask[y0:y1,x0:x1]); xs+=x0; ys+=y0
            if not len(xs):
                n = np.argmin((sx+.5-x)**2+(sy+.5-y)**2)
                rgb = art[sy[n],sx[n],:3]
            else:
                weights = np.exp(-((xs+.5-x)**2+(ys+.5-y)**2)/(max(.5,radius*.47)**2*2))
                rgb = np.average(art[ys,xs,:3],axis=0,weights=weights)
            colors.append((*((rgb/255) * (1 if k<=segments//2 else .55)),1))
    for i in range(len(coords)-1):
        for k in range(segments):
            a = i*segments+k; b = i*segments+(k+1)%segments
            faces.append((a,b,b+segments,a+segments))
    faces += [tuple(reversed(range(segments))),tuple(range(len(verts)-segments,len(verts)))]
    if axis=='x':
        faces = [f[::-1] for f in faces]
    obj = make_mesh(name, verts, faces, finish)
    if paint:
        layer = obj.data.color_attributes.new(name='Finish',type='BYTE_COLOR',domain='POINT')
        layer.data.foreach_set('color_srgb', np.asarray(colors,dtype='f').ravel())
    for poly in obj.data.polygons: poly.use_smooth = len(poly.vertices)==4
    # Put the origin at the part, so rotating a button or pod turns it in place.
    center = sum((v.co for v in obj.data.vertices),Vector())/len(verts)
    for v in obj.data.vertices: v.co -= center
    obj.location = center
    return obj


def ink_shape(name, mask, x, y, z, mat, scale=1):
    """Outline lettering and emblems as editable, shallow extrusions, including counters."""
    edges = {}
    for row,col in zip(*np.where(mask)):
        pts = ((col,row),(col+1,row),(col+1,row+1),(col,row+1))
        for a,b in zip(pts,pts[1:]+pts[:1]):
            if (b,a) in edges: del edges[b,a]
            else: edges[a,b] = True
    outgoing = {}
    for a,b in edges: outgoing.setdefault(a,[]).append(b)
    data = bpy.data.curves.new(name,'CURVE'); data.dimensions='2D'; data.fill_mode='BOTH'; data.extrude=.07
    while outgoing:
        start = pt = next(iter(outgoing)); loop=[]
        while True:
            loop.append(pt)
            nxt = outgoing[pt].pop()
            if not outgoing[pt]: del outgoing[pt]
            pt=nxt
            if pt==start: break
        if len(loop)<3: continue
        p=np.array(loop,float)
        # Cut pixel corners but retain exact placement and holes.
        q=(p+np.roll(p,-1,axis=0))*.5
        sp=data.splines.new('POLY'); sp.points.add(len(q)-1)
        for v,(px,py) in zip(sp.points,q): v.co=(px*scale,-py*scale,0,1)
        sp.use_cyclic_u=True
    obj=bpy.data.objects.new(name,data); bpy.context.collection.objects.link(obj)
    obj.location=screen(x,y,z); data.materials.append(mat)
    return obj


# An orthographic ellipse fit to the port-side paint-over gives the two
# projected rim diameters and its major-axis angle in the PAL camera.
SOCKET_XY = np.array([52.602,54.278])
SOCKET_RADIUS = 89.664 / 2
SEAT_RADIUS = 26.65
SEAT_DEPTH = 26.2
SOCKET_SEGMENTS = 192
angle = math.radians(56.452)
foreshortening = 65.441 / 89.664
major = np.array([math.cos(angle), math.sin(angle), 0])
minor = np.array([-major[1]*foreshortening,major[0]*foreshortening,
                  math.sqrt(1-foreshortening**2)])
socket_axis = np.cross(major, minor)
theta = np.arange(SOCKET_SEGMENTS)*2*math.pi/SOCKET_SEGMENTS
circle = np.outer(np.cos(theta),major)+np.outer(np.sin(theta),minor)
socket_centre = np.array([*SOCKET_XY,9.0])


def socket(deck_obj, side, mirror, finish):
    def local(pt):
        x,y,z=pt
        return screen(325-x if mirror else 5+x,128+y,z)

    # Form a flat seat for the tilted circular mouth in the curved deck.
    # Move both shell surfaces together so the shoulder retains its thickness.
    bpy.context.view_layer.update()
    matrix=deck_obj.matrix_world
    inverse=matrix.inverted()
    adjustments=[]
    for v in deck_obj.data.vertices:
        wx,wy,_=matrix @ v.co
        delta=np.array([(160-wx if mirror else wx+160),-wy])-SOCKET_XY
        u=delta @ major[:2]
        w=delta @ minor[:2]/foreshortening**2
        radial=math.hypot(u,w)/SOCKET_RADIUS
        if radial>=2.65: continue
        t=min(1,max(0,(2.65-radial)/1.55))
        weight=t*t*(3-2*t)
        hit,position,_,_=deck_obj.ray_cast(inverse @ Vector((wx,wy,150)),(0,0,-1))
        if not hit:
            # At a silhouette vertex, floating-point rounding can put the ray
            # just outside the shell. Sample the same shoulder slightly inward.
            inward=Vector(local(socket_centre))-Vector((wx,wy,0))
            inward.z=0
            inward.normalize()
            hit,position,_,_=deck_obj.ray_cast(inverse @ (Vector((wx,wy,150))+.15*inward),(0,0,-1))
        if hit:
            dz=socket_centre[2]+w*minor[2]-(matrix @ position).z
            adjustments.append((v.index,dz*weight))
    for i,dz in adjustments: deck_obj.data.vertices[i].co.z+=dz
    deck_obj.data.update()
    bpy.context.view_layer.update()

    rim=socket_centre+SOCKET_RADIUS*circle
    count=len(rim)
    def mesh(name,rings,start_cap=False,end_cap=False):
        verts=[local(p) for ring in rings for p in ring]
        faces=[]
        for k in range(len(rings)-1):
            for i in range(count):
                j=(i+1)%count
                faces.append((k*count+i,(k+1)*count+i,(k+1)*count+j,k*count+j))
        if start_cap: faces.append(tuple(range(count)))
        if end_cap: faces.append(tuple(reversed(range(len(verts)-count,len(verts)))))
        if mirror: faces=[f[::-1] for f in faces]
        return make_mesh(side+' - '+name,verts,faces,finish)

    # Trim the deck only inside the opening seen by the PAL camera. The
    # circular interior below it is modeled along the inclined socket axis.
    cutter=mesh('bore tool',[rim-[0,0,85],rim+[0,0,85]],True,True)
    mod=deck_obj.modifiers.new(side+' circular bore','BOOLEAN')
    mod.operation='DIFFERENCE'; mod.solver='EXACT'; mod.object=cutter
    bpy.context.view_layer.objects.active=deck_obj
    bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(cutter,do_unlink=True)

    t=np.linspace(0,1,40)
    radii=SEAT_RADIUS+(SOCKET_RADIUS-SEAT_RADIUS)*(1-t)**1.4
    wall=mesh('recess wall',[socket_centre-SEAT_DEPTH*f*socket_axis+r*circle for f,r in zip(t,radii)])
    base=socket_centre-SEAT_DEPTH*socket_axis
    fractions=np.linspace(1,.025,17)
    floor=mesh('inset floor',[base+SEAT_RADIUS*f*circle for f in fractions],end_cap=True)
    for obj,name,samples in ((wall,'Wall depth',t),(floor,'Seat radius',fractions)):
        for p in obj.data.polygons: p.use_smooth=True
        data=obj.data.attributes.new(name,'FLOAT','POINT')
        data.data.foreach_set('value',np.repeat(samples,count).astype('f'))
    return wall,floor


def build(rom,output):
    hud=unpack(rom,0x58f64); globe=unpack(rom,0x62cc0)
    finish=painted_finish()
    def mirrored(a): return np.concatenate([a,a[:,::-1]],axis=1)
    deck=mirrored(direct(hud,0x26a8,160,128))
    header=mirrored(direct(hud,0x2a4,128,36))
    def thickness(x,y,half,t):
        roll=12*math.exp(-((y-27)/16)**2)
        channel=3*math.exp(-((y-(108-23*math.cos((x-160)/43)))/3)**2)
        return (0, 5+roll+5*(1-math.cos(x*np.pi/160))/2-channel)
    hull=[shell('Cockpit  -  rolled alloy shell',deck,deck[:,:,3]>0,(5,128),finish,'x',1.25,1,5,thickness,paint=False)]
    for side,mirror in [('Port',False),('Starboard',True)]:
        hull.extend(socket(hull[0],side,mirror,finish))
    cyan=header[:,:,1].astype(int)-header[:,:,0].astype(int)>32
    surround=header[:,:,3]>0
    rail=np.zeros_like(surround)
    rail[34:,61:-61]=surround[34:,61:-61]
    header_parts=[shell('Overhead  -  LED lower rail',header,rail,(37,0),finish,'x',1,1,1,
                         lambda x,y,h,t:(1,1),paint=False),
                  shell('Overhead  -  chrome surround',header,surround & ~rail,(37,0),finish,'x',1.5,1,4,
                         lambda x,y,h,t:(0,6+h*.32),paint=False),
                  shell('Overhead  -  inset cyan lens',header,cyan,(37,0),finish,'x',2,1,2,
                         lambda x,y,h,t:(13,h*.26),paint=False)]
    orbs=build_orbs(screen,material,finish,hud)
    for x,flip in [(63,1),(267,-1)]:
        bpy.ops.mesh.primitive_cube_add(size=21,location=screen(x,180,52))
        cube=bpy.context.object; cube.name='Level meter'
        cube.rotation_euler=(.24,-.44*flip,.03*flip)
        cube.data.materials.append(material('Meter green',(.13,.52,.06)))
        for poly in cube.data.polygons:
            c=(.08,.29,.03) if poly.normal.z>.5 else (.15,.54,.05) if poly.normal.y else (.24,.61,.08)
            cube.data.materials.append(material('Meter facet',c));poly.material_index=len(cube.data.materials)-1
    lcd=material('Display ink',(.002,.073,.085))
    facepath=Path('C:/Windows/Fonts/tahomabd.ttf')
    face=bpy.data.fonts.load(str(facepath)) if facepath.exists() else bpy.data.fonts.get('Bfont')
    def lettering(label,x,y,size,z,mat):
        curve=bpy.data.curves.new(label,'FONT')
        if face: curve.font=face
        curve.body=label;curve.size=size;curve.align_x='CENTER'
        obj=bpy.data.objects.new(label,curve);bpy.context.collection.objects.link(obj)
        obj.location=screen(x,y,z);curve.materials.append(mat)
    for label,x,y,size in [('TRACKS',98,16,8),('00',127,23,16),('TIME',177,16,8),('00:00',227,23,16)]:
        lettering(label,x,y,size,18,lcd)
    word=bpy.data.images.load(str(Path(__file__).resolve().parents[1]/'assets'/'SegaWordmarkHD.png'))
    word.scale(360,120); pixels=np.array(word.pixels[:]).reshape(120,360,4)[::-1]
    for name,mask,z,rgb in [('White outline',pixels[:,:,3]>.5,24,(1,1,1)),
                            ('Blue lettering',(pixels[:,:,3]>.5)&(pixels[:,:,0]<.3)&(pixels[:,:,2]>.2),24.2,(.001,.12,.37)),
                            ('Registration',(pixels[:,:,3]>.5)&(pixels[:,:,2]<.15),24.3,(.012,.012,.012))]:
        ink_shape('SEGA  -  '+name,mask,269,231,z,material(name,rgb),24/360)
    bpy.data.images.remove(word)
    lettering('Stop',165,246,17,32,material('Caption charcoal',(.012,.022,.032)))
    lettering('No disc',165,84,16,32,material('Status green',(.17,.99,.34)))
    # Distance to the modeled socket lip controls the chrome reflection.
    alloy=hull[0]; bpy.context.view_layer.update()
    xy=np.array([(alloy.matrix_world @ v.co)[:2] for v in alloy.data.vertices])
    xy=np.stack([160-np.abs(xy[:,0]),-xy[:,1]],axis=1)
    rim=SOCKET_XY+SOCKET_RADIUS*circle[:,:2]; distance=np.full(len(xy),np.inf)
    for a,b in zip(rim,np.roll(rim,-1,axis=0)):
        delta=b-a
        t=np.clip(((xy-a)*delta).sum(axis=1)/np.dot(delta,delta),0,1)
        distance=np.minimum(distance,np.linalg.norm(xy-a-t[:,None]*delta,axis=1))
    attr=alloy.data.attributes.new('Distance to socket','FLOAT','POINT')
    attr.data.foreach_set('value',distance.astype('f'))
    procedural_finish(hull[:1],'Rolled alloy')
    procedural_finish(hull[1::2],'Pearl socket')
    procedural_finish(hull[2::2],'Olive seat')
    for piece,name in zip(header_parts,('Display rail','Display surround','Display glass')):
        procedural_finish([piece],name,overhead=True)
    return header_parts,hull,orbs

def main():
    rom,outdir = map(Path,sys.argv[sys.argv.index('--')+1:])
    outdir.mkdir(exist_ok=True,parents=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene
    scene.render.engine='CYCLES'; scene.cycles.samples=4
    scene.render.film_transparent=True
    scene.view_settings.view_transform='Standard'
    scene.render.image_settings.color_mode='RGBA'
    scene.world=bpy.data.worlds.new('Neutral fill')
    scene.world.color=(.04,.04,.04)
    bpy.ops.object.light_add(type='AREA',location=(-90,60,160))
    lamp=bpy.context.object; lamp.data.energy=1200; lamp.data.shape='DISK'; lamp.data.size=110
    lamp.rotation_euler=(-lamp.location).to_track_quat('-Z','Y').to_euler()
    header,hull,orbs=build(rom.read_bytes(),outdir)
    scene.render.dither_intensity=0
    model=[o for o in scene.objects if o.type in {'MESH','CURVE','FONT'}]
    all_geometry=tuple(model)
    bpy.ops.object.camera_add(location=(0,0,500))
    cam=bpy.context.object; cam.name='PAL front camera'; cam.data.type='ORTHO'
    cam.data.clip_end=2000; cam.data.sensor_fit='HORIZONTAL'; scene.camera=cam
    def render(name,visible,w,h,span):
        visible=set(visible)
        for obj in all_geometry: obj.hide_render=obj not in visible
        cam.data.ortho_scale=span
        scene.render.resolution_x=w;scene.render.resolution_y=h
        scene.render.resolution_percentage=100
        scene.render.filepath=str(outdir/name)
        bpy.ops.render.render(write_still=True)
    orb_parts=[part for body in orbs for part in (body,*body.children)]
    alternate={p for i,body in enumerate(orbs) if i>=8 and i!=21 for p in (body,*body.children)}
    model=[o for o in model if o not in alternate]
    positions=[body.location.copy() for body in orbs]
    for i,body in enumerate(orbs):
        body.location=(-112+(i%8)*32,48-(i//8)*32,20)
    render('SaturnOrbsHD.png',orb_parts,2048,1024,256)
    for body,pos in zip(orbs,positions): body.location=pos
    for obj in alternate: obj.hide_viewport=True
    cam.location=screen(165,18,500)
    render('SaturnHeaderHD.png',header,1024,144,256)
    cam.location=screen(165,192,500)
    render('SaturnHullHD.png',hull,1280,512,320)
    cam.location=(0,0,500);cam.rotation_euler=(0,0,0)
    visible=set(model)
    for obj in all_geometry: obj.hide_render=obj not in visible
    cam.data.ortho_scale=330
    scene.render.resolution_x=3840;scene.render.resolution_y=2979
    for screen_data in bpy.data.screens:
        for area in screen_data.areas:
            if area.type=='VIEW_3D':
                space=area.spaces.active
                space.region_3d.view_distance=370;space.region_3d.view_location=(0,0,4)
                space.region_3d.view_rotation=Vector((-.25,.38,-1)).to_track_quat('-Z','Y')
                space.region_3d.view_perspective='ORTHO'
                space.overlay.show_overlays=False
                space.shading.type='MATERIAL'
                space.clip_end=2000
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.preferences.filepaths.save_version=0
    bpy.ops.wm.save_as_mainfile(filepath=str(outdir/'SaturnHUD.blend'))

if __name__=='__main__':
    main()
