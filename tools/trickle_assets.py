"""Trickle's 3D props, modelled in Blender and exported to trickle/assets.js.

Build everything from scratch, save the .blend, and export:
    blender -b --factory-startup -P tools/trickle_assets.py -- all tools/trickle_assets.blend trickle/assets.js

Or, after editing tools/trickle_assets.blend by hand, re-export only:
    blender -b tools/trickle_assets.blend -P tools/trickle_assets.py -- export trickle/assets.js

Units: one Blender unit = one design cell of the level grid (the game scales by its grid factor).
Every object in the "assets" collection is exported, modifiers applied, as triangles grouped by
material name. A material's colour comes from its custom property "hex". Materials whose names start
with "glow" are exported as a separate part so the game can light them (house windows).
Blender is Z-up; the export converts to Y-up with the object's front (-Y) facing +Z.
"""
import bpy, bmesh, json, math, os, random, sys
from mathutils import Matrix, Vector

PAL = {
    'wall': '#fff4dd', 'roof': '#ff6b3d', 'trim': '#ffffff', 'door': '#7a4a2a', 'glow': '#2b4a66',
    'chimney': '#b5654a', 'wood': '#9a6a3c', 'wood2': '#6b4426', 'paddle': '#3db8ff', 'stone': '#c4bfb4',
    'stone2': '#a29d93', 'concrete': '#d9d5cb', 'concrete2': '#bdb8ad', 'steel': '#4f6f8a', 'steel2': '#35506a',
    'leaf': '#3fa34d', 'leaf2': '#62c04a', 'leaf3': '#2e8a3e', 'rock': '#9aa3ad', 'rock2': '#7d8792',
    'flower': '#ff6fa8', 'flower2': '#ffd23f', 'red': '#e0453a',
}


def srgb_to_lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def material(name):
    m = bpy.data.materials.get(name)
    if not m:
        m = bpy.data.materials.new(name)
        hx = PAL[name.split('.')[0]]
        m['hex'] = hx
        r, g, b = (int(hx[i:i + 2], 16) / 255 for i in (1, 3, 5))
        m.diffuse_color = (srgb_to_lin(r), srgb_to_lin(g), srgb_to_lin(b), 1)
    return m


class Asset:
    """Collects bmesh geometry for one object; each add_* call tags its faces with a material."""

    def __init__(self, name, bevel=0.0):
        self.name, self.bevel, self.bm, self.mats = name, bevel, bmesh.new(), []

    def _tag(self, geom, mat):
        if mat not in self.mats:
            self.mats.append(mat)
        idx = self.mats.index(mat)
        faces = {f for v in geom for f in v.link_faces} if geom and isinstance(geom[0], bmesh.types.BMVert) else geom
        for f in faces:
            f.material_index = idx

    def _place(self, verts, mat_, loc=(0, 0, 0), scale=(1, 1, 1), rot=(0, 0, 0)):
        M = (Matrix.Translation(loc) @ Matrix.Rotation(rot[2], 4, 'Z') @ Matrix.Rotation(rot[1], 4, 'Y')
             @ Matrix.Rotation(rot[0], 4, 'X') @ Matrix.Diagonal((*scale, 1)))
        bmesh.ops.transform(self.bm, matrix=M, verts=verts)
        self._tag(verts, mat_)
        return verts

    def box(self, size, loc, mat, rot=(0, 0, 0)):
        v = bmesh.ops.create_cube(self.bm, size=1)['verts']
        return self._place(v, mat, loc, size, rot)

    def cyl(self, r1, r2, depth, loc, mat, seg=8, rot=(0, 0, 0)):
        v = bmesh.ops.create_cone(self.bm, cap_ends=True, segments=seg, radius1=r1, radius2=r2, depth=depth)['verts']
        return self._place(v, mat, loc, (1, 1, 1), rot)

    def blob(self, r, loc, mat, seed, squash=1.0, jitter=0.18):
        v = bmesh.ops.create_icosphere(self.bm, subdivisions=1, radius=r)['verts']
        rnd = random.Random(seed)
        for vert in v:
            vert.co *= 1 + rnd.uniform(-jitter, jitter)
            vert.co.z *= squash
        return self._place(v, mat, loc)

    def poly(self, pts, faces, mat):
        """Raw verts + faces (indices into pts)."""
        vs = [self.bm.verts.new(p) for p in pts]
        fs = [self.bm.faces.new([vs[i] for i in f]) for f in faces]
        self._tag(fs, mat)
        return fs

    def gable(self, w, d, h, z, mat_roof, mat_end, over=0.12):
        """Pitched roof along X: footprint w (x) by d (y), ridge h above z, with overhang."""
        x, y = w / 2 + over, d / 2 + over
        p = [(-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z), (-x, 0, z + h), (x, 0, z + h)]
        self.poly(p, [(0, 1, 5, 4), (2, 3, 4, 5), (0, 3, 2, 1)], mat_roof)
        xe = w / 2
        self.poly([(-xe, -d / 2, z), (-xe, 0, z + h * (d / 2) / y), (-xe, d / 2, z)], [(0, 1, 2)], mat_end)
        self.poly([(xe, d / 2, z), (xe, 0, z + h * (d / 2) / y), (xe, -d / 2, z)], [(0, 1, 2)], mat_end)

    def finish(self, coll):
        me = bpy.data.meshes.new(self.name)
        self.bm.normal_update()
        bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces)
        self.bm.to_mesh(me)
        self.bm.free()
        for m in self.mats:
            me.materials.append(material(m))
        ob = bpy.data.objects.new(self.name, me)
        coll.objects.link(ob)
        if self.bevel:
            b = ob.modifiers.new('Bevel', 'BEVEL')
            b.width, b.segments, b.limit_method, b.angle_limit = self.bevel, 1, 'ANGLE', math.radians(50)
        return ob


def windows(a, w, d, z, xs, ys=None):
    """Glowing windows with white frames on front/back (y faces) and optionally the sides."""
    for x in xs:
        for sy in (-1, 1):
            a.box((.42, .05, .44), (x, sy * (d / 2 + .01), z), 'trim')
            a.box((.32, .06, .34), (x, sy * (d / 2 + .02), z), 'glow')
    for y in ys or []:
        for sx in (-1, 1):
            a.box((.05, .42, .44), (sx * (w / 2 + .01), y, z), 'trim')
            a.box((.06, .32, .34), (sx * (w / 2 + .02), y, z), 'glow')


def build(coll):
    # --- houses: front is -Y (faces the camera in game) ---
    a = Asset('house_a', bevel=.03)                                   # cottage
    a.box((1.9, 1.9, .16), (0, 0, .08), 'stone')
    a.box((1.7, 1.7, 1.3), (0, 0, .73), 'wall')
    a.gable(1.7, 1.7, .95, 1.38, 'roof', 'wall')
    a.box((.28, .28, .7), (.45, .38, 2.05), 'chimney')
    a.box((.42, .07, .66), (0, -.86, .49), 'door')
    windows(a, 1.7, 1.7, .95, [-.52, .52], [0])
    a.box((.5, .16, .12), (-.52, -.93, .7), 'wood')                  # flower box
    a.box((.42, .1, .08), (-.52, -.95, .8), 'flower')
    a.finish(coll)

    a = Asset('house_b', bevel=.03)                                   # tall house, hipped roof
    a.box((1.7, 1.7, .16), (0, 0, .08), 'stone')
    a.box((1.5, 1.5, 2.1), (0, 0, 1.13), 'wall')
    a.box((1.56, 1.56, .1), (0, 0, 1.2), 'trim')                     # floor band
    a.cyl(1.3, 0, .95, (0, 0, 2.66), 'roof', seg=4, rot=(0, 0, math.pi / 4))
    a.box((.42, .07, .66), (0, -.76, .49), 'door')
    windows(a, 1.5, 1.5, .95, [-.42, .42])
    windows(a, 1.5, 1.5, 1.7, [-.42, .42], [0])
    a.box((.8, .3, .08), (0, -.9, 1.42), 'wood')                     # little balcony
    a.box((.8, .04, .22), (0, -1.03, 1.55), 'wood2')
    a.finish(coll)

    a = Asset('house_c', bevel=.03)                                   # long cottage with porch
    a.box((2.5, 1.7, .16), (0, 0, .08), 'stone')
    a.box((2.3, 1.5, 1.15), (0, 0, .65), 'wall')
    a.gable(2.3, 1.5, .85, 1.22, 'roof', 'wall', over=.14)
    a.box((.42, .07, .64), (-.55, -.76, .48), 'door')
    windows(a, 2.3, 1.5, .86, [.25, .8], [0])
    a.box((1.5, .55, .07), (-.3, -1.05, 1.2), 'roof')               # porch roof
    for x in (-1.0, .4):
        a.box((.09, .09, 1.05), (x, -1.25, .66), 'wood')
    a.box((.24, .24, .55), (-.8, .35, 1.75), 'chimney')
    a.finish(coll)

    # --- water wheel: the spinning part turns about X; the frame stands still ---
    a = Asset('wheel_spin')
    n = 16
    for k in range(n):
        t = k / n * 2 * math.pi
        a.box((.32, .1, .44), (0, math.cos(t) * 1.02, math.sin(t) * 1.02), 'wood', rot=(t, 0, 0))          # rim: thin side radial
    for k in range(12):
        t = k / 12 * 2 * math.pi
        a.box((.5, .08, .4), (0, math.cos(t) * 1.2, math.sin(t) * 1.2), 'paddle', rot=(t + math.pi / 2, 0, 0))   # paddles stick out
    for k in range(4):
        t = k / 4 * math.pi
        a.box((.1, 2.0, .1), (0, 0, 0), 'wood2', rot=(t, 0, 0))
    a.cyl(.2, .2, .5, (0, 0, 0), 'wood2', seg=8, rot=(0, math.pi / 2, 0))
    a.finish(coll)

    a = Asset('wheel_frame', bevel=.02)
    for sx in (-.42, .42):
        a.box((.12, .14, 1.4), (sx, -.35, .55), 'wood2', rot=(.3, 0, 0))
        a.box((.12, .14, 1.4), (sx, .35, .55), 'wood2', rot=(-.3, 0, 0))
    a.cyl(.07, .07, 1.1, (0, 0, 1.2), 'steel', seg=6, rot=(0, math.pi / 2, 0))
    a.box((1.1, 1.2, .12), (0, 0, -.1), 'stone')
    a.finish(coll)

    # --- dam: a concrete pier (used twice) and the sluice gate. Origin at the base, 9.4 tall ---
    a = Asset('dam_pier', bevel=.05)
    a.box((2.3, 1.6, 9.4), (0, 0, 4.7), 'concrete')
    for k in range(1, 6):                                            # pour lines
        a.box((2.34, 1.64, .06), (0, 0, k * 1.6), 'concrete2')
    a.poly([(-.35, -.8, 0), (.35, -.8, 0), (.35, -2.2, 0), (-.35, -2.2, 0), (-.35, -.8, 7.2), (.35, -.8, 7.2)],
           [(0, 3, 2, 1), (0, 1, 5, 4), (1, 2, 5), (3, 0, 4), (2, 3, 4, 5)], 'concrete2')   # downstream buttress
    a.box((2.6, 2.1, .35), (0, 0, 9.55), 'concrete2')                # walkway
    for x in (-1.15, 0, 1.15):
        a.box((.07, .07, .55), (x, -.98, 10.0), 'steel2')
    a.box((2.4, .05, .06), (0, -.98, 10.25), 'red')                  # handrail
    for sx in (-1.18, 1.18):
        a.box((.16, .4, 9.2), (sx, 0, 4.6), 'steel2')               # gate guide rails
    a.finish(coll)

    a = Asset('dam_gate', bevel=.03)
    a.box((3.0, .5, 7.6), (0, 0, 0), 'steel')
    for z in (-2.8, -1.2, .4, 2.0):
        a.box((3.04, .62, .22), (0, 0, z), 'steel2')
    a.cyl(.45, .45, .1, (0, -.4, 3.3), 'red', seg=10, rot=(math.pi / 2, 0, 0))   # handwheel
    a.finish(coll)

    # --- nature ---
    a = Asset('pine')
    a.cyl(.13, .1, .7, (0, 0, .35), 'wood2', seg=5)
    for k, (r, hgt, z) in enumerate([(.8, 1.0, .95), (.62, .9, 1.55), (.42, .8, 2.1)]):
        a.cyl(r, 0, hgt, (0, 0, z), 'leaf3' if k % 2 else 'leaf', seg=7)
    a.finish(coll)

    a = Asset('oak')
    a.cyl(.15, .11, 1.0, (0, 0, .5), 'wood2', seg=5)
    a.blob(.72, (0, 0, 1.45), 'leaf2', 1, squash=.85)
    a.blob(.5, (.4, .2, 1.15), 'leaf', 2)
    a.blob(.45, (-.35, -.25, 1.2), 'leaf', 3)
    a.finish(coll)

    a = Asset('bush')
    a.blob(.42, (0, 0, .25), 'leaf2', 4, squash=.8)
    a.blob(.32, (.35, .1, .2), 'leaf', 5, squash=.8)
    for k, (x, y) in enumerate([(.1, -.38), (-.25, -.25), (.38, -.2)]):
        a.box((.09, .09, .09), (x, y, .42), 'flower' if k % 2 else 'flower2')
    a.finish(coll)

    for name, seed, sc in (('rock_a', 7, (1, .9, .7)), ('rock_b', 8, (1.3, .8, .6))):
        a = Asset(name)
        v = a.blob(.8, (0, 0, .2), 'rock', seed, jitter=.25)
        bmesh.ops.scale(a.bm, vec=sc, verts=v)
        a.blob(.35, (.55, .3, .05), 'rock2', seed + 10, jitter=.25)
        a.finish(coll)

    a = Asset('pond_rim')                                              # ring of stones, radius 1.9
    for k in range(14):
        t = k / 14 * 2 * math.pi
        a.blob(.3, (math.cos(t) * 1.95, math.sin(t) * 1.95, .05), 'stone' if k % 3 else 'stone2', 20 + k, squash=.7)
    a.finish(coll)


def export(path):
    coll = bpy.data.collections['assets']
    dg = bpy.context.evaluated_depsgraph_get()
    out = {}
    for ob in sorted(coll.objects, key=lambda o: o.name):
        me = ob.evaluated_get(dg).to_mesh()
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.triangulate(bm, faces=bm.faces)
        parts, pal = {}, {}
        for f in bm.faces:
            m = ob.material_slots[f.material_index].material
            key = m.name.split('.')[0]
            pal[key] = m.get('hex', PAL.get(key, '#ff00ff'))
            arr = parts.setdefault(key, [])
            for v in f.verts:
                co = ob.matrix_world @ v.co
                arr += [round(co.x, 3), round(co.z, 3), round(-co.y, 3)]
        bm.free()
        ob.evaluated_get(dg).to_mesh_clear()
        out[ob.name] = {'pal': pal, 'parts': parts}
        print(f'{ob.name}: {sum(len(p) for p in parts.values()) // 9} tris')
    with open(path, 'w') as fh:
        fh.write('// Generated by tools/trickle_assets.py from tools/trickle_assets.blend. Do not edit by hand.\n')
        fh.write('window.TRICKLE_ASSETS = ' + json.dumps(out, separators=(',', ':')) + ';\n')


def main():
    args = sys.argv[sys.argv.index('--') + 1:]
    mode = args[0]
    if mode == 'all':
        blend, js = args[1], args[2]
        for ob in list(bpy.data.objects):
            bpy.data.objects.remove(ob)
        coll = bpy.data.collections.new('assets')
        bpy.context.scene.collection.children.link(coll)
        build(coll)
        # lay them out in a row so the .blend is easy to browse
        for k, ob in enumerate(sorted(coll.objects, key=lambda o: o.name)):
            ob.location.x = k * 4
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(blend))
        for ob in coll.objects:
            ob.location.x = 0
        bpy.context.view_layer.update()
        export(js)
    elif mode == 'export':
        coll = bpy.data.collections['assets']
        keep = {ob.name: ob.location.copy() for ob in coll.objects}
        for ob in coll.objects:
            ob.location = (0, 0, 0)
        bpy.context.view_layer.update()
        export(args[1])
        for ob in coll.objects:
            ob.location = keep[ob.name]


main()
