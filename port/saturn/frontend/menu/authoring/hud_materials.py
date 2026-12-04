"""Procedural finishes for the modeled cockpit. All dimensions are in PAL layout units."""
import bpy
import numpy as np


def linear(hex_color):
    rgb = (int(hex_color[i:i+2], 16)/255 for i in (0,2,4))
    return tuple(c/12.92 if c <= .04045 else ((c+.055)/1.055)**2.4 for c in rgb) + (1,)


def finish(objects, kind, *, overhead=False):
    mat = bpy.data.materials.new('HD ' + kind)
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    link = mat.node_tree.links.new
    shader = nodes.get('Principled BSDF')
    def node(type_name, label):
        n=nodes.new(type_name); n.label=label
        return n
    def put(value, socket):
        if isinstance(value, bpy.types.NodeSocket): link(value,socket)
        else: socket.default_value=value
    def number(op, a, b=0):
        n=node('ShaderNodeMath',op.title()); n.operation=op
        put(a,n.inputs[0]); put(b,n.inputs[1])
        return n.outputs[0]
    def ramp(source, stops, title):
        n=node('ShaderNodeValToRGB',title)
        cr=n.color_ramp; cr.interpolation='EASE'
        cr.elements.remove(cr.elements[1])
        for i,(p,color) in enumerate(stops):
            e=cr.elements[0] if i==0 else cr.elements.new(p)
            e.position=p
            e.color=linear(color) if isinstance(color,str) else (color,color,color,1)
        link(source,n.inputs[0]); return n.outputs[0]
    def mix(base, top, fac, title):
        n=node('ShaderNodeMixRGB',title)
        for i,v in enumerate((fac,base,top)): put(linear(v) if isinstance(v,str) else v,n.inputs[i])
        return n.outputs[0]
    # Construction coordinates follow the mesh when the part moves. Mirroring in
    # the shader keeps the bilateral finish continuous across the deck centre.
    uv=node('ShaderNodeUVMap','Machining coordinates'); uv.uv_map='Machining'
    sep=node('ShaderNodeSeparateXYZ','Layout');link(uv.outputs[0],sep.inputs[0])
    x=number('ABSOLUTE',sep.outputs[0]); y=sep.outputs[1]
    x=number('SUBTRACT',128 if overhead else 160,x)
    view=node('ShaderNodeNewGeometry','Polished reflection');inc=node('ShaderNodeSeparateXYZ','View direction')
    link(view.outputs['Incoming'],inc.inputs[0])
    vx=number('MULTIPLY',inc.outputs[0],number('SIGN',sep.outputs[0]))
    rx=number('ADD',x,number('MULTIPLY',vx,5))
    ry=number('ADD',y,number('MULTIPLY',inc.outputs[1],6))
    def ellipse(cx,cy,w,h,tilt=0,reflect=False):
        dx=number('SUBTRACT',rx if reflect else x,cx)
        dy=number('SUBTRACT',ry if reflect else y,cy)
        if tilt: dx=number('SUBTRACT',dx,number('MULTIPLY',dy,tilt))
        u=number('DIVIDE',dx,w); v=number('DIVIDE',dy,h)
        return number('SQRT',number('ADD',number('MULTIPLY',u,u),number('MULTIPLY',v,v)))
    def spot(c,cx,cy,w,h,tilt,color,core=0):
        mask=ramp(ellipse(cx,cy,w,h,tilt,True),[(core,1),(1,0)],'Reflection footprint')
        return mix(c,color,mask,'Reflected softbox')
    def attribute(name):
        n=node('ShaderNodeAttribute',name); n.attribute_name=name
        return n.outputs['Fac']
    rough=.31; metal=.46
    if kind=='Pearl socket':
        c=ramp(number('DIVIDE',ry,100),[(0,'90995f'),(.17,'c7cda9'),(.44,'c8caa9'),
               (.62,'9aab83'),(.85,'788649'),(1,'424721')],'Pearl falloff')
        c=spot(c,51,32,31,18,.65,'daddbb')
        c=spot(c,50,47,13.8,10.8,.15,'fffff3',.54)
        c=spot(c,26,41,6.4,6,-.1,'fffef3',.48)
        c=spot(c,74,67,8,30,-.72,'bbc394',.03)
        c=spot(c,77,85,9,19,-.85,'4e582f')
        # Elliptical reflections roll over the curved back and the lower wall.
        crown=ellipse(38,34,19,20,-.52,True)
        crown=ramp(crown,[(.58,0),(.83,.12),(.94,.83),(1,0)],'Upper pearl crescent')
        c=mix(c,'f7f7d7',crown,'Crown reflection')
        wall=attribute('Wall depth')
        lip=ramp(wall,[(0,.95),(.13,.10),(.22,0)],'Outer edge occlusion')
        lower=ramp(number('DIVIDE',y,97),[(.5,0),(.85,.9),(1,1)],'Lower rim')
        c=mix(c,'202804',number('MULTIPLY',lip,lower),'Lower socket shadow')
        band=ramp(wall,[(0,0),(.065,.40),(.14,0),(.26,.08),(.37,.66),(.48,0),(.68,.12),(.83,.51),(1,0)],'Rolled pearl bands')
        c=mix(c,'c5cda1',number('MULTIPLY',band,lower),'Pearl reflections')
        c=spot(c,80,67,6,18,-.54,'647a4b',.16)
        c=spot(c,64,90,22,6,-1.05,'34421a',.50)
        rough=.19;metal=.26
    elif kind=='Olive seat':
        c=ramp(number('DIVIDE',x,73),[(.12,'90a660'),(.58,'90a65f'),(1,'788b46')],'Seat enamel')
        seat=attribute('Seat radius')
        edge=ramp(seat,[(.78,0),(.84,.28),(.96,.72),(1,.89)],'Machined bevel')
        edge_color=ramp(number('DIVIDE',y,96),[(.48,'dce4a4'),(.61,'bdc989'),(.78,'9ba965'),(1,'68743d')],'Seat edge light')
        c=mix(c,edge_color,edge,'Enamel bevel')
        rough=.43;metal=.12
    elif kind=='Rolled alloy':
        # The roll drops from the two shoulders into a shallow central cowl.
        top=number('MULTIPLY',ramp(number('DIVIDE',x,160),[(0,.115),(.2,.058),(.57,.25),(1,.3)],'Rolled edge'),128)
        v=number('DIVIDE',number('SUBTRACT',ry,top),110)
        c=ramp(v,[(0,'171820'),(.055,'383944'),(.2,'686a7c'),(.57,'989bad'),(1,'d0d3de')],'Rolled silver')
        c=spot(c,8,16,28,12,-.8,'dce0eb')
        c=spot(c,4,82,46,100,.02,'363849',.22)
        c=spot(c,73,91,17,43,-.58,'f2f6ff',.16)
        dist=number('DIVIDE',attribute('Distance to socket'),16)
        rolled=ramp(dist,[(0,.8),(.12,1),(.35,.72),(.7,.12),(1,0)],'Socket edge polish')
        rim_color=ramp(number('DIVIDE',y,100),[(0,'202126'),(.28,'17181d'),(.45,'333642'),(.66,'c3c9d8'),(.88,'f4f8ff'),(1,'fbfbff')],'Polished surround')
        c=mix(c,rim_color,rolled,'Rolled socket edge')
        # Diagonal join in the outside shoulder panel.
        seam=number('ABSOLUTE',number('SUBTRACT',y,number('SUBTRACT',80,number('MULTIPLY',x,.68))))
        outside=ramp(number('DIVIDE',x,35),[(.55,1),(.95,0)],'Shoulder only')
        c=mix(c,'262b39',number('MULTIPLY',outside,ramp(number('DIVIDE',seam,1.3),[(0,.92),(1,0)],'Panel joint')),'Shoulder seam')
        # Folded lower panels, in mirrored PAL layout units. Both sides of the
        # arched join belong to the same tilted ellipse on each half of the deck.
        u=number('DIVIDE',x,160)
        front=ramp(u,[(0,'383848'),(.08,'404050'),(.13,'505060'),(.19,'606878'),
                  (.27,'787890'),(.36,'808098'),(.50,'80889a'),(.58,'808098'),
                  (.65,'8890a0'),(.72,'9098b0'),(.80,'a0a8c0'),(1,'aeb8cc')],'Front alloy')
        back=ramp(u,[(0,'303038'),(.08,'383840'),(.13,'505060'),(.19,'707888'),
                 (.27,'9098aa'),(.39,'a0a8bc'),(.55,'b0b8cc'),(.60,'b0b8ce'),
                 (.70,'a1abc1'),(.80,'b6bfd2'),(1,'c8d2e2')],'Alloy below cowl')
        lower=mix(back,front,ramp(number('DIVIDE',y,128),[(.69,0),(1,1)],'Panel depth'),'Lower silver')
        # The white reflection widens towards the viewer. Its inner core is flat.
        centre=number('ADD',rx,number('MULTIPLY',.33,number('SUBTRACT',ry,96)))
        focus=ramp(number('DIVIDE',y,128),[(.75,0),(1,.72)],'Centre strip focus')
        centre=number('ADD',centre,number('MULTIPLY',number('SUBTRACT',centre,142),focus))
        shine=ramp(number('DIVIDE',centre,160),[(.82,0),(.86,.14),(.889,.53),(.915,1)],
                   'Centre strip reflection')
        rise=ramp(number('DIVIDE',ry,100),[(.68,0),(.78,.24),(.85,.57),(.92,1)],'Rear falloff')
        lower=mix(lower,'f8f8f8',number('MULTIPLY',shine,rise),'Bright centre strip')

        # The shoulder reflection runs diagonally off the lower edge of the
        # socket. It ends at the cut in the sheet instead of wrapping the pod.
        stripe=number('SUBTRACT',rx,number('ADD',63,number('MULTIPLY',1.06,number('SUBTRACT',ry,96))))
        breadth=ramp(number('DIVIDE',number('ABSOLUTE',stripe),19),
                     [(0,1),(.26,1),(.51,.62),(.8,.12),(1,0)],'Shoulder light width')
        cut=number('SUBTRACT',number('ADD',x,y),187)
        cutoff=ramp(number('DIVIDE',number('ADD',cut,3),6),[(0,1),(.37,.98),(.64,.06),(1,0)],
                    'Diagonal edge of reflection')
        lower=mix(lower,'f8f8f8',number('MULTIPLY',breadth,cutoff),'Diagonal socket reflection')

        dy=number('SUBTRACT',y,231.12)
        ex=number('DIVIDE',number('ADD',number('SUBTRACT',x,52.59),number('MULTIPLY',.56391,dy)),50.875)
        ey=number('DIVIDE',dy,150.677)
        implicit=number('SUBTRACT',number('ADD',number('MULTIPLY',ex,ex),number('MULTIPLY',ey,ey)),1)
        # Divide by the gradient to keep the groove width constant through its turn.
        gx=number('DIVIDE',ex,50.875)
        gy=number('ADD',number('MULTIPLY',.56391,gx),number('DIVIDE',ey,150.677))
        gradient=number('SQRT',number('ADD',number('MULTIPLY',gx,gx),number('MULTIPLY',gy,gy)))
        sd=number('DIVIDE',implicit,number('MULTIPLY',2,gradient))
        groove=ramp(number('ABSOLUTE',sd),[(0,.9),(.35,.72),(.87,0)],'Panel groove')
        outer_ink=ramp(number('DIVIDE',y,128),[(.63,'8b95a7'),(.78,'738099'),
                       (1,'465269')],'Outer groove depth')
        inner_ink=ramp(number('DIVIDE',y,128),[(.65,'748095'),(.76,'a7afbc'),
                       (.91,'b4b9c1'),(1,'adb3bf')],'Inner groove reflection')
        inner=ramp(number('ADD',ex,.5),[(.38,0),(.70,1)],'Facing rail')
        lower=mix(lower,mix(outer_ink,inner_ink,inner,'Groove metal'),groove,'Recessed join')
        lip=ramp(number('ABSOLUTE',number('SUBTRACT',sd,1.1)),[(0,.24),(.85,0)],'Sheet bevel')
        lower=mix(lower,'e5ebf3',lip,'Lit groove edge')
        start=ramp(u,[(.49,1),(.64,0)],'Pod shoulder transition')
        lower_mask=ramp(number('DIVIDE',number('SUBTRACT',y,number('MULTIPLY',18,start)),100),
                        [(.64,0),(.80,1)],'Lower alloy extent')
        c=mix(c,lower,lower_mask,'Front panel finish')
        # Rear cowl in layout units. The rolled top and recessed lip follow
        # different curves; only the inside of the lower lip catches the light.
        dx=number('SUBTRACT',160,x)
        dx2=number('MULTIPLY',dx,dx)
        rear_top=number('SUBTRACT',36.61,number('MULTIPLY',.001391,dx2))
        depth=number('SUBTRACT',y,rear_top)
        shoulder=ramp(number('DIVIDE',x,160),[(.50,1),(.55,.94),(.60,.52),(.65,.13),(.73,0)],'Shoulder falloff')
        face=ramp(number('DIVIDE',depth,18),[(0,0),(1,1)],'Level cowl face')
        datum=number('MULTIPLY',number('MULTIPLY',.001391,dx2),face)
        exposure=number('MULTIPLY',number('SUBTRACT',depth,datum),number('ADD',1,number('MULTIPLY',1.28,shoulder)))
        rear=ramp(number('DIVIDE',exposure,44),[
            (0,'060605'),(.035,'161610'),(.10,'292a29'),(.19,'363838'),
            (.36,'4e525c'),(.50,'686f7f'),(.68,'9099af'),(.84,'bbc3d5'),(1,'dce2ed')],
            'Rear alloy from rim to face')
        oval=number('MAXIMUM',0,number('SUBTRACT',1,number('DIVIDE',dx2,57.83**2)))
        middle=number('ADD',40.22,number('MULTIPLY',6.67,oval))
        half=number('MULTIPLY',number('SQRT',oval),number('SUBTRACT',9,number('MULTIPLY',2.35,oval)))
        edge=number('SUBTRACT',y,number('ADD',middle,half))
        ends=ramp(number('DIVIDE',x,160),[(.635,0),(.653,1)],'Recess ends')
        def lip_mask(profile):
            # Map signed distance [-6,+2] to the colour ramp's unit interval.
            return ramp(number('DIVIDE',number('ADD',edge,6),8),profile,'Lip cross section')
        light=lip_mask([(0,0),(.33,.02),(.62,.29),(.67,.32),(.75,0)])
        rear=mix(rear,'a6aeb5',number('MULTIPLY',light,oval),'Inside bevel reflection')
        shade=lip_mask([(0,0),(.65,0),(.75,.82),(.83,.48),(.96,0)])
        rear=mix(rear,'353842',number('MULTIPLY',ends,shade),'Lower lip shadow')
        back=number('ABSOLUTE',number('SUBTRACT',y,number('SUBTRACT',middle,half)))
        backshade=ramp(number('DIVIDE',back,1.2),[(0,.42),(1,0)],'Upper return')
        rear=mix(rear,'111215',number('MULTIPLY',ends,backshade),'Upper return shadow')
        across=ramp(number('DIVIDE',x,160),[(.495,0),(.555,1)],'Rear alloy width')
        down=ramp(number('DIVIDE',depth,52),[(.50,1),(.94,0)],'Rear alloy transition')
        rear_mask=number('MULTIPLY',across,down)
        c=mix(c,rear,rear_mask,'Recessed rear cowl')
        rough=.27;metal=.62
    elif kind=='Display glass':
        c=ramp(number('DIVIDE',rx,128),[(0,'00b5c2'),(.49,'00d1d5'),(1,'95f1f0')],'Cyan glass')
        rough=.16;metal=.1
    else:
        c=ramp(number('DIVIDE',ry,36),[(0,'171822'),(.16,'414354'),(.49,'555866'),(.83,'dedfe8'),(1,'272b36')],'Bezel chrome')
        if kind=='Display rail': c=linear('90919d')
        rough=.22;metal=.7

    # Keep period colours under the fixed menu lighting. The clear coat and fine
    # roughness variation are lit by the studio and respond to camera movement.
    put(c,shader.inputs['Base Color']); put(c,shader.inputs['Emission Color'])
    shader.inputs['Emission Strength'].default_value=.89
    shader.inputs['Metallic'].default_value=metal
    shader.inputs['Coat Weight'].default_value=.24
    shader.inputs['Coat Roughness'].default_value=.21
    noise=node('ShaderNodeTexNoise','Microfinish'); noise.inputs['Scale'].default_value=2.2
    noise.inputs['Detail'].default_value=1
    link(uv.outputs[0],noise.inputs['Vector'])
    put(number('ADD',rough-.04,number('MULTIPLY',noise.outputs['Fac'],.08)),shader.inputs['Roughness'])

    if kind=='Rolled alloy':
        # The recess sits in shadow. Limit interreflection from the pearl pods
        # here so their two bright reflections do not run through the cowl.
        diffuse=node('ShaderNodeEmission','Shadowed rear alloy')
        # Keep the lower metal's narrow reflections legible under the fixed HUD camera.
        visibility=number('MULTIPLY',lower_mask,number('SUBTRACT',1,rear_mask))
        influence=number('ADD',rear_mask,visibility)
        ratio=number('DIVIDE',visibility,number('MAXIMUM',.0001,influence))
        put(mix(rear,lower,ratio,'Calibrated deck response'),diffuse.inputs['Color'])
        coat=node('ShaderNodeMixShader','Rear cowl light response')
        put(number('MULTIPLY',influence,.97),coat.inputs[0])
        link(shader.outputs[0],coat.inputs[1]);link(diffuse.outputs[0],coat.inputs[2])
        link(coat.outputs[0],nodes.get('Material Output').inputs['Surface'])

    # Lay out the node tree by dependency, starting at the surface output.
    output=nodes.get('Material Output')
    levels={}
    def place(n,depth):
        if levels.get(n,-1)>=depth: return
        levels[n]=depth
        for inp in n.inputs:
            for edge in inp.links: place(edge.from_node,depth+1)
    place(output,0)
    rows={}
    for n,depth in levels.items():
        row=rows.get(depth,0); n.location=(-depth*225,-row*260); rows[depth]=row+1

    bpy.context.view_layer.update()
    for obj in objects:
        mesh=obj.data
        layer=mesh.uv_layers.new(name=uv.uv_map)
        coords=[]
        for vertex in mesh.vertices:
            wx,wy,_=obj.matrix_world @ vertex.co
            coords.append((wx,128-wy if overhead else -wy))
        ids=np.empty(len(mesh.loops),dtype='i')
        mesh.loops.foreach_get('vertex_index',ids)
        layer.uv.foreach_set('vector',np.asarray(coords,dtype='f')[ids].ravel())
        mesh.materials.clear();mesh.materials.append(mat)
        paint=mesh.color_attributes.get('Finish')
        if paint: mesh.color_attributes.remove(paint)
