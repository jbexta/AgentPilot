"""Scene evaluation shared by the editor, video preview and offline renderer."""
import json
import math
from bisect import bisect_right
from uuid import uuid4

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient, QTransform

SOLIDS = ('Box', 'Sphere', 'Cylinder', 'Cone', 'Pyramid', 'Prism', 'Wedge')
KINDS = (*SOLIDS, 'Camera', 'Light', 'Group')
DEFAULT = [0, 0, 0, 0, 0, 0, 1, 45, 1, 1, 1]
CAMERA = [0, 2, 8, -14, 0, 0, 1, 45, 1, 1, 1]


def node(kind, name):
    pose = CAMERA if kind == 'Camera' else [4, 6, 5, *DEFAULT[3:]] if kind == 'Light' else DEFAULT
    return dict(id=uuid4().hex, kind=kind, name=name, pose=pose.copy(), keys={},
                color='#59b6ee', physics=False, parent=None)


def new_scene():
    return dict(fps=30, frames=150, transparent=False,
                objects=[node(k, k) for k in ('Box', 'Camera', 'Light')])


def read_scene(path):
    with open(path, encoding='utf-8') as file:
        data = json.load(file)
    try:
        objects = data['objects']
        groups = {o['id'] for o in objects if o['kind'] == 'Group'}
        if (not isinstance(objects, list) or not any(o['kind'] == 'Camera' for o in objects)
                or len({o['id'] for o in objects}) != len(objects)
                or not isinstance(data['transparent'], bool)
                or not isinstance(data['fps'], int) or not 1 <= data['fps'] <= 120
                or not isinstance(data['frames'], int) or not 1 <= data['frames'] <= 36000):
            raise ValueError
        for o in objects:
            if (o['kind'] not in KINDS or not isinstance(o['name'], str)
                    or not isinstance(o['id'], str) or not o['id']
                    or not isinstance(o['color'], str) or not QColor.isValidColor(o['color'])
                    or not isinstance(o['physics'], bool)
                    or o['parent'] is not None and (o['parent'] not in groups or o['kind'] == 'Group')
                    or o['physics'] and (o['parent'] or o['kind'] not in SOLIDS)
                    or not all(k.isdecimal() and str(int(k)) == k and int(k) < 36000 for k in o['keys'].keys())):
                raise ValueError
            for p in [o['pose'], *o['keys'].values()]:
                if isinstance(p, list) and len(p) == 8:
                    p.extend([1, 1, 1])
                if (not isinstance(p, list) or len(p) != 11 or
                        not all(math.isfinite(v) and abs(v) <= 10000 for v in p)
                        or min(p[8:]) < .01 or p[6] < .01 or not 1 <= p[7] <= 175):
                    raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        raise ValueError('Invalid 3D Studio scene') from exc
    return data


def rotation(pose):
    x, y, z = map(math.radians, pose[3:6])
    a, b, c = math.cos(x), math.cos(y), math.cos(z)
    d, e, f = math.sin(x), math.sin(y), math.sin(z)
    return np.array([[b*c+e*d*f, e*d*c-b*f, e*a],
                     [a*f, a*c, -d], [b*d*f-e*c, b*d*c+e*f, b*a]])


CORNERS = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * .5
FACES = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1),
         (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))


def surface(bottom, top):
    """Join a base to a matching top or a single apex."""
    n = len(bottom)
    faces = [list(range(n))]
    if len(top) == 1:
        faces.extend([j, n, (j+1)%n] for j in range(n))
    else:
        faces.append(list(reversed(range(n, 2*n))))
        faces.extend([j, n+j, n+(j+1)%n, (j+1)%n] for j in range(n))
    return np.vstack((bottom, top)), faces


def ring(y, count=32):
    return [(.5 * math.cos(a), y, .5 * math.sin(a))
            for a in np.arange(count) * (2 * math.pi / count)]


DISK = QPainterPath()
DISK.addEllipse(QPointF(), 1, 1)
PRIMITIVES = {
    'Box': (CORNERS, FACES),
    'Cylinder': surface(ring(-.5), ring(.5)),
    'Cone': surface(ring(-.5), [(0, .5, 0)]),
    'Pyramid': surface(CORNERS[[0, 4, 5, 1]], [(0, .5, 0)]),
    'Prism': surface(ring(-.5, 6), ring(.5, 6)),
    'Wedge': (CORNERS, [(0, 1, 2), (4, 6, 5), (0, 4, 5, 1),
                        (0, 2, 6, 4), (1, 5, 6, 2)]),
}


def face_data(vertices, faces):
    # Cache local geometry once. Normals transform by inverse scale then rotation.
    a, b, c = vertices[[face[:3] for face in faces]].transpose(1, 0, 2)
    centers = np.array([vertices[list(face)].mean(axis=0) for face in faces])
    return vertices, faces, centers, np.cross(b-a, c-a)


MESHES = {kind: face_data(*mesh) for kind, mesh in PRIMITIVES.items()}


class Scene:
    def __init__(self, data):
        self.data = data
        self.nodes = {o['id']: o for o in data['objects']}
        self.times = {i: sorted(map(int, o['keys'])) for i, o in self.nodes.items()}
        self.lights = [i for i, o in self.nodes.items() if o['kind'] == 'Light']
        self.dynamic = [i for i, o in self.nodes.items() if o['physics']]
        self.bodies = [i for i, o in self.nodes.items() if o['kind'] in SOLIDS]
        self.animated = bool(self.dynamic) or any(len(t) > 1 for t in self.times.values())
        self.static = {}
        for i, obj in self.nodes.items():
            parent = obj['parent']
            if len(self.times[i]) <= 1 and (not parent or len(self.times[parent]) <= 1):
                self.static[i] = self.transform(i, 0)
        self.positions = [{i: self.pose(i, 0)[:3].copy() for i in self.dynamic}]
        self.velocity = {i: np.zeros(3) for i in self.dynamic}

    def pose(self, i, frame):
        obj, times = self.nodes[i], self.times[i]
        if not times:
            return np.array(obj['pose'], float)
        right = bisect_right(times, frame)
        a, b = times[max(0, right-1)], times[min(right, len(times)-1)]
        start = np.array(obj['keys'][str(a)], float)
        if a == b or frame == a:
            return start
        return start + (np.array(obj['keys'][str(b)]) - start) * ((frame-a)/(b-a))

    def transform(self, i, frame):
        if i in self.static:
            return self.static[i]
        pose = self.pose(i, frame)
        matrix = rotation(pose)
        parent = self.nodes[i]['parent']
        if parent:
            group, basis = self.transform(parent, frame)
            pose[:3] = group[:3] + basis @ pose[:3] * group[6]
            pose[6] *= group[6]
            matrix = basis @ matrix
        return pose, matrix

    def simulate(self, frame):
        """Fixed substeps, cached by scene frame. Use axis-aligned bounds for collisions."""
        if not self.dynamic:
            return
        fps = self.data['fps']
        steps = math.ceil(120 / fps)
        dt = 1 / (steps * fps)
        while len(self.positions) <= frame:
            t = len(self.positions)
            pos = {i: v.copy() for i, v in self.positions[-1].items()}
            radii = {}
            for i in self.bodies:
                pose, basis = self.transform(i, t)
                pos.setdefault(i, pose[:3])
                half = pose[6] * pose[8:] * .5
                radii[i] = np.linalg.norm(basis * half, axis=1) if self.nodes[i]['kind'] == 'Sphere' else np.abs(basis) @ half
            for _ in range(steps):
                for i, v in self.velocity.items():
                    v[1] -= 9.81 * dt
                    pos[i] += v * dt
                    floor = radii[i][1] - 1
                    if pos[i][1] < floor:
                        pos[i][1] = floor
                        v[1] = abs(v[1]) * .45
                for i, v in self.velocity.items():
                    for j in self.bodies:
                        if j == i or j in self.velocity and j < i:
                            continue
                        delta = pos[i] - pos[j]
                        overlap = radii[i] + radii[j] - abs(delta)
                        axis = overlap.argmin()
                        if overlap[axis] <= 0:
                            continue
                        moving = j in self.velocity
                        sign = 1 if delta[axis] >= 0 else -1
                        shift = sign * overlap[axis] / (1 + moving)
                        pos[i][axis] += shift
                        if moving:
                            pos[j][axis] -= shift
                        speed = v[axis] - (self.velocity[j][axis] if moving else 0)
                        if speed * sign < 0:
                            impulse = 1.45 * speed / (1 + moving)
                            v[axis] -= impulse
                            if moving:
                                self.velocity[j][axis] += impulse
            self.positions.append({i: pos[i] for i in self.dynamic})

    def camera_view(self, camera, frame, height):
        if isinstance(camera, str):
            if camera not in self.nodes or self.nodes[camera]['kind'] != 'Camera':
                raise ValueError('Linked camera is missing from the scene')
            eye, view = self.transform(camera, frame)
        else:
            eye, view = np.array(camera), rotation(camera)
        return eye[:3], view, height * .5 / math.tan(math.radians(eye[7]) * .5)

    def render(self, frame, camera, width, height, picks=None):
        frame = min(max(0, frame), self.data['frames']-1)
        eye, view, focal = self.camera_view(camera, frame, height)
        self.simulate(frame)
        lights = [self.transform(i, frame)[0][:3] for i in self.lights]
        pixels = np.empty((height, width, 4), np.uint8)
        image = QImage(pixels.data, width, height, pixels.strides[0], QImage.Format_RGBA8888)
        image.fill(Qt.transparent if self.data['transparent'] else QColor('#202837'))
        shapes = []
        half_w, half_h = width/2, height/2
        slope_x, slope_y = half_w/focal, half_h/focal
        for i in self.bodies:
            pose, basis = self.transform(i, frame)
            center = self.positions[frame][i] if i in self.velocity else pose[:3]
            x, y, z = local = (center - eye) @ view
            size = pose[6] * pose[8:]
            # Reject objects outside the camera frustum before computing face lighting.
            radius = .5 * math.hypot(*size)
            far = radius - z
            if far <= .01 or abs(x) > radius + slope_x*far or abs(y) > radius + slope_y*far:
                continue
            color = QColor(self.nodes[i]['color'])
            kind = self.nodes[i]['kind']
            if kind == 'Sphere':
                if z >= -.01:
                    continue
                scale = -focal/z
                # Map a unit disk onto the projected ellipsoid, including its shading.
                axes = (view.T[:2] @ basis) * (size * scale / 2)
                axes[1] *= -1
                (a, _), (b, c) = np.linalg.cholesky(axes @ axes.T)
                transform = QTransform(a, b, 0, c, half_w+x*scale, half_h-y*scale)
                direction = ((lights[0] - center) @ view)[:2] if lights else np.zeros(2)
                direction *= .5 / max(1, np.linalg.norm(direction))
                gradient = QRadialGradient(QPointF(direction[0], -direction[1]), 1.45)
                gradient.setColorAt(0, color.lighter(140))
                gradient.setColorAt(1, color.darker(350))
                brush = QBrush(gradient)
                brush.setTransform(transform)
                shapes.append((z, i, brush, transform.map(DISK)))
                continue
            mesh, faces, centers, normals = MESHES[kind]
            points = (mesh * size) @ (basis.T @ view) + local
            # Project shared vertices once. None marks points behind the near plane.
            screen = [QPointF(half_w-x*focal/z, half_h+y*focal/z) if z < -.01 else None
                      for x, y, z in points.tolist()]
            mids = (centers * size) @ basis.T + center
            normal = (normals / size) @ basis.T
            offsets = mids - eye
            visible = np.flatnonzero(np.vecdot(normal, offsets) < 0)
            normal /= np.sqrt(np.vecdot(normal, normal))[:, None]
            shades = np.full(len(faces), .35)
            for light in lights:
                rays = light - mids
                lengths = np.maximum(.001, np.sqrt(np.vecdot(rays, rays)))
                shades += np.maximum(0, np.vecdot(normal, rays) / lengths)
            depths = offsets @ view[:, 2]
            for j in visible:
                depth = depths[j]
                polygon = [screen[k] for k in faces[j]]
                if None in polygon:
                    poly = points[list(faces[j])]
                    clipped = []
                    for a, b in zip(poly, np.roll(poly, -1, axis=0)):
                        if a[2] < -.01:
                            clipped.append(a)
                        if (a[2] < -.01) != (b[2] < -.01):
                            clipped.append(a + (b-a)*((-.01-a[2])/(b[2]-a[2])))
                    if not clipped:
                        continue
                    depth = np.mean([p[2] for p in clipped])
                    polygon = [QPointF(half_w-x*focal/z, half_h+y*focal/z) for x, y, z in clipped]
                shapes.append((depth, i, color.lighter(int(100*shades[j])), QPolygonF(polygon)))
        with QPainter(image) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            for _, i, brush, shape in sorted(shapes, key=lambda s: s[0]):
                painter.setBrush(brush)
                if isinstance(shape, QPainterPath):
                    painter.setPen(Qt.NoPen)
                    painter.drawPath(shape)
                else:
                    # Cover antialiasing gaps between neighboring faces.
                    painter.setPen(QPen(brush, .7))
                    painter.drawPolygon(shape)
                if picks is not None:
                    picks.append((i, shape))
        return pixels


def show_page(name):
    from gui.gui_utils.helpers import find_main
    pages = find_main().main_pages
    if name not in pages.pages:
        pages.goto_page('settings')
        pages = pages.pages['settings']
    pages.goto_page(name)
    return pages.pages[name]
