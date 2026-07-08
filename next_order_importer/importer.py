import json
import math
import os
import struct
import tempfile
from pathlib import Path

import bpy
from bpy.props import BoolProperty, StringProperty
from bpy_extras.io_utils import ImportHelper
from mathutils import Quaternion


GLTF_MAGIC = 0x46546C67
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942
GLTF_FLOAT = 5126
ACCESSOR_COMPONENTS = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT4": 16,
}


class NextOrderImportError(RuntimeError):
    pass


def _pad4(data, pad_byte):
    while len(data) % 4:
        data += pad_byte
    return data


def read_glb_chunks(filepath):
    data = Path(filepath).read_bytes()
    if len(data) < 12:
        raise NextOrderImportError(f"{filepath}: too small to be a GLB")
    magic, version, _length = struct.unpack_from("<III", data, 0)
    if magic != GLTF_MAGIC or version != 2:
        raise NextOrderImportError(f"{filepath}: expected binary glTF 2.0")

    offset = 12
    gltf = None
    binary = b""
    while offset + 8 <= len(data):
        chunk_len, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        chunk = data[offset:offset + chunk_len]
        offset += chunk_len
        if chunk_type == JSON_CHUNK:
            gltf = json.loads(chunk.decode("utf-8").rstrip("\x00 "))
        elif chunk_type == BIN_CHUNK:
            binary = chunk
    if gltf is None:
        raise NextOrderImportError(f"{filepath}: missing JSON chunk")
    return gltf, binary


def write_glb_chunks(filepath, gltf, binary):
    gltf.setdefault("buffers", [{"byteLength": 0}])
    gltf["buffers"][0]["byteLength"] = len(binary)
    json_chunk = _pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    bin_chunk = _pad4(bytes(binary), b"\x00")
    total = 12 + 8 + len(json_chunk) + (8 + len(bin_chunk) if bin_chunk else 0)
    with open(filepath, "wb") as handle:
        handle.write(struct.pack("<III", GLTF_MAGIC, 2, total))
        handle.write(struct.pack("<II", len(json_chunk), JSON_CHUNK))
        handle.write(json_chunk)
        if bin_chunk:
            handle.write(struct.pack("<II", len(bin_chunk), BIN_CHUNK))
            handle.write(bin_chunk)


def _buffer_bytearray(gltf, binary):
    buffers = gltf.get("buffers", [])
    if len(buffers) > 1:
        raise NextOrderImportError("External or multi-buffer GLBs are not supported")
    return bytearray(binary)


def _read_float_accessor(gltf, binary, accessor_index):
    accessors = gltf.get("accessors", [])
    views = gltf.get("bufferViews", [])
    accessor = accessors[accessor_index]
    if accessor.get("sparse"):
        raise NextOrderImportError("Sparse animation accessors are not supported")
    if accessor.get("componentType") != GLTF_FLOAT:
        raise NextOrderImportError("Only FLOAT animation accessors are supported")
    accessor_type = accessor.get("type")
    components = ACCESSOR_COMPONENTS.get(accessor_type)
    if components is None:
        raise NextOrderImportError(f"Unsupported accessor type: {accessor_type}")
    view = views[accessor["bufferView"]]
    offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    stride = view.get("byteStride", components * 4)
    rows = []
    for index in range(accessor["count"]):
        values = struct.unpack_from(
            f"<{components}f", binary, offset + index * stride
        )
        rows.append(values[0] if components == 1 else list(values))
    return rows


def _append_float_accessor(gltf, binary, values, accessor_type):
    components = ACCESSOR_COMPONENTS[accessor_type]
    while len(binary) % 4:
        binary.append(0)
    byte_offset = len(binary)
    if components == 1:
        for value in values:
            binary.extend(struct.pack("<f", float(value)))
    else:
        for row in values:
            if len(row) != components:
                raise NextOrderImportError(
                    f"Expected {components} components for {accessor_type}, got {len(row)}"
                )
            binary.extend(struct.pack(f"<{components}f", *[float(v) for v in row]))

    gltf.setdefault("bufferViews", []).append({
        "buffer": 0,
        "byteOffset": byte_offset,
        "byteLength": len(binary) - byte_offset,
    })
    accessor = {
        "bufferView": len(gltf["bufferViews"]) - 1,
        "componentType": GLTF_FLOAT,
        "count": len(values),
        "type": accessor_type,
    }
    if values:
        if components == 1:
            flat = [float(v) for v in values]
            accessor["min"] = [min(flat)]
            accessor["max"] = [max(flat)]
        else:
            cols = list(zip(*values))
            accessor["min"] = [float(min(col)) for col in cols]
            accessor["max"] = [float(max(col)) for col in cols]
    gltf.setdefault("accessors", []).append(accessor)
    gltf.setdefault("buffers", [{"byteLength": 0}])
    gltf["buffers"][0]["byteLength"] = len(binary)
    return len(gltf["accessors"]) - 1


def _normalize_quat_xyzw(values):
    mag = math.sqrt(sum(float(v) * float(v) for v in values))
    if mag <= 1e-12:
        return [0.0, 0.0, 0.0, 1.0]
    return [float(v) / mag for v in values]


def _slerp_xyzw(a, b, t):
    a = _normalize_quat_xyzw(a)
    b = _normalize_quat_xyzw(b)
    dot = sum(a[i] * b[i] for i in range(4))
    if dot < 0.0:
        b = [-v for v in b]
        dot = -dot
    if dot > 0.9995:
        return _normalize_quat_xyzw([a[i] + t * (b[i] - a[i]) for i in range(4)])
    theta0 = math.acos(max(-1.0, min(1.0, dot)))
    theta = theta0 * t
    sin_theta = math.sin(theta)
    sin_theta0 = math.sin(theta0)
    s0 = math.cos(theta) - dot * sin_theta / sin_theta0
    s1 = sin_theta / sin_theta0
    return [s0 * a[i] + s1 * b[i] for i in range(4)]


def _sample_gltf_track(times, values, interpolation, target_path, time):
    if not times:
        raise NextOrderImportError("Animation sampler has no input keys")
    ts = [float(v) for v in times]
    if time <= ts[0]:
        return list(values[1] if interpolation == "CUBICSPLINE" else values[0])
    if time >= ts[-1]:
        last = len(ts) - 1
        return list(values[last * 3 + 1] if interpolation == "CUBICSPLINE" else values[last])

    hi = 1
    while hi < len(ts) and ts[hi] < time:
        hi += 1
    lo = hi - 1
    t0, t1 = ts[lo], ts[hi]
    dt = t1 - t0
    u = (time - t0) / dt if dt > 0.0 else 0.0

    if interpolation == "CUBICSPLINE":
        if len(values) != len(times) * 3:
            raise NextOrderImportError("CUBICSPLINE output count does not equal input_count * 3")
        v0 = [float(v) for v in values[lo * 3 + 1]]
        out0 = [float(v) for v in values[lo * 3 + 2]]
        in1 = [float(v) for v in values[hi * 3]]
        v1 = [float(v) for v in values[hi * 3 + 1]]
        u2 = u * u
        u3 = u2 * u
        out = [
            (2.0 * u3 - 3.0 * u2 + 1.0) * v0[i]
            + (u3 - 2.0 * u2 + u) * dt * out0[i]
            + (-2.0 * u3 + 3.0 * u2) * v1[i]
            + (u3 - u2) * dt * in1[i]
            for i in range(len(v0))
        ]
        return _normalize_quat_xyzw(out) if target_path == "rotation" else out

    a = [float(v) for v in values[lo]]
    b = [float(v) for v in values[hi]]
    if target_path == "rotation":
        return _slerp_xyzw(a, b, u)
    return [a[i] + u * (b[i] - a[i]) for i in range(len(a))]


def bake_cubicspline_samplers(gltf, binary, fps=30.0):
    if fps <= 0.0:
        raise NextOrderImportError("Animation bake FPS must be positive")
    binary = _buffer_bytearray(gltf, binary)
    baked = 0
    for anim in gltf.get("animations", []) or []:
        samplers = anim.get("samplers", []) or []
        sampler_paths = {}
        for channel in anim.get("channels", []) or []:
            target = channel.get("target", {}) or {}
            path = target.get("path")
            if path in {"translation", "rotation", "scale"}:
                sampler_paths.setdefault(channel.get("sampler"), path)

        for sampler_index, sampler in enumerate(samplers):
            if sampler.get("interpolation", "LINEAR") != "CUBICSPLINE":
                continue
            target_path = sampler_paths.get(sampler_index)
            if target_path not in {"translation", "rotation", "scale"}:
                continue
            times = _read_float_accessor(gltf, binary, sampler["input"])
            values = _read_float_accessor(gltf, binary, sampler["output"])
            if not times:
                continue
            end_time = float(times[-1])
            frame_count = int(math.floor(end_time * fps + 0.5)) + 1
            frame_count = max(frame_count, 1)
            baked_times = [min(end_time, frame / fps) for frame in range(frame_count)]
            baked_values = []
            previous_quat = None
            for time in baked_times:
                value = _sample_gltf_track(times, values, "CUBICSPLINE", target_path, time)
                if target_path == "rotation":
                    value = _normalize_quat_xyzw(value)
                    if previous_quat is not None and sum(previous_quat[i] * value[i] for i in range(4)) < 0.0:
                        value = [-v for v in value]
                    previous_quat = value
                baked_values.append(value)
            sampler["input"] = _append_float_accessor(gltf, binary, baked_times, "SCALAR")
            sampler["output"] = _append_float_accessor(
                gltf, binary, baked_values,
                "VEC4" if target_path == "rotation" else "VEC3",
            )
            sampler["interpolation"] = "LINEAR"
            baked += 1

    if baked:
        extras = gltf.setdefault("asset", {}).setdefault("extras", {})
        extras["next_order_importer"] = {
            "cubicspline_bake": {
                "fps": float(fps),
                "samplers": baked,
            }
        }
    return gltf, binary, baked


def _make_collection_name(filepath):
    parent = Path(filepath).parent
    if parent.name.lower() == "model":
        code = parent.parent.name
    else:
        code = parent.name or Path(filepath).stem
    clean = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in code)
    return f"NextOrder_{clean or 'model'}"


def _is_skinned_mesh(obj):
    return obj.type == "MESH" and any(mod.type == "ARMATURE" for mod in obj.modifiers)


def _bounds_for_meshes(objects):
    skinned = [obj for obj in objects if _is_skinned_mesh(obj)]
    meshes = skinned or [obj for obj in objects if obj.type == "MESH"]
    if not meshes:
        return None
    mins = [math.inf, math.inf, math.inf]
    maxs = [-math.inf, -math.inf, -math.inf]
    for obj in meshes:
        for vert in obj.data.vertices:
            co = obj.matrix_world @ vert.co
            for index in range(3):
                mins[index] = min(mins[index], co[index])
                maxs[index] = max(maxs[index], co[index])
    return tuple(mins), tuple(maxs)


def _hide_common_helpers(objects):
    helper_names = {"Icosphere"}
    hidden = []
    for obj in objects:
        if obj.type == "MESH" and obj.name.split(".")[0] in helper_names and not _is_skinned_mesh(obj):
            obj.hide_viewport = True
            obj.hide_render = True
            hidden.append(obj.name)
    return hidden


def import_next_order_glb(context, filepath, bake_cubic=True, collection_name="", hide_helpers=True):
    if not os.path.isfile(filepath):
        raise NextOrderImportError(f"File not found: {filepath}")

    fps = float(context.scene.render.fps or 30)
    if int(context.scene.render.fps) != 30 or context.scene.render.fps_base != 1.0:
        context.scene.render.fps = 30
        context.scene.render.fps_base = 1.0
        fps = 30.0

    import_path = filepath
    temp_glb_path = None
    baked = 0
    if bake_cubic:
        gltf, binary = read_glb_chunks(filepath)
        gltf, binary, baked = bake_cubicspline_samplers(gltf, binary, fps)
        if baked:
            handle = tempfile.NamedTemporaryFile(
                prefix="next_order_blender_", suffix=".glb", delete=False
            )
            temp_glb_path = handle.name
            handle.close()
            write_glb_chunks(temp_glb_path, gltf, binary)
            import_path = temp_glb_path

    pre_objects = set(bpy.data.objects)
    pre_actions = set(bpy.data.actions)
    try:
        result = bpy.ops.import_scene.gltf(filepath=import_path)
        if result != {'FINISHED'}:
            raise NextOrderImportError(f"glTF import returned {result}")
    finally:
        if temp_glb_path:
            try:
                os.remove(temp_glb_path)
            except OSError:
                pass

    new_objects = [obj for obj in bpy.data.objects if obj not in pre_objects]
    new_actions = [action for action in bpy.data.actions if action not in pre_actions]
    if not new_objects:
        raise NextOrderImportError("Blender imported no objects from the GLB")

    name = collection_name.strip() or _make_collection_name(filepath)
    collection = bpy.data.collections.new(name)
    context.scene.collection.children.link(collection)
    for obj in new_objects:
        for source in list(obj.users_collection):
            source.objects.unlink(obj)
        collection.objects.link(obj)

    collection["NextOrder_source_glb"] = bpy.path.abspath(filepath)
    collection["NextOrder_cubicspline_baked_samplers"] = int(baked)
    collection["NextOrder_importer"] = "Next Order Importer"
    hidden_helpers = _hide_common_helpers(new_objects) if hide_helpers else []
    if hidden_helpers:
        collection["NextOrder_hidden_helpers"] = ",".join(hidden_helpers)

    bpy.ops.object.select_all(action='DESELECT')
    for obj in new_objects:
        obj.select_set(True)
    armatures = [obj for obj in new_objects if obj.type == "ARMATURE"]
    context.view_layer.objects.active = armatures[0] if armatures else new_objects[0]

    bounds = _bounds_for_meshes(new_objects)
    return collection, new_objects, new_actions, baked, bounds, hidden_helpers


class NEXTORDER_OT_import_glb(bpy.types.Operator, ImportHelper):
    bl_idname = "next_order.import_glb"
    bl_label = "Import Next Order GLB"
    bl_description = "Import a Next Order extractor model.glb without New Century axis conversion"
    bl_options = {'REGISTER', 'UNDO'}

    filename_ext = ".glb"
    filter_glob: StringProperty(default="*.glb", options={'HIDDEN'})

    bake_cubic: BoolProperty(
        name="Bake Cubic Animation",
        description="Pre-bake glTF CUBICSPLINE transform tracks to 30 fps LINEAR keys before Blender import",
        default=True,
    )

    collection_name: StringProperty(
        name="Collection Name",
        description="Optional collection name; empty uses NextOrder_<folder>",
        default="",
    )

    hide_helpers: BoolProperty(
        name="Hide Helper Meshes",
        description="Hide common non-skinned Unity helper meshes such as Icosphere",
        default=True,
    )

    def execute(self, context):
        try:
            collection, objects, actions, baked, bounds, hidden_helpers = import_next_order_glb(
                context,
                self.filepath,
                bake_cubic=self.bake_cubic,
                collection_name=self.collection_name,
                hide_helpers=self.hide_helpers,
            )
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}

        parts = [
            f"Imported {len(objects)} object(s)",
            f"{len(actions)} action(s)",
            f"{baked} baked sampler(s)",
        ]
        if hidden_helpers:
            parts.append(f"{len(hidden_helpers)} helper(s) hidden")
        if bounds:
            mins, maxs = bounds
            parts.append(f"Z [{mins[2]:.3f}, {maxs[2]:.3f}]")
            if mins[2] < -0.5:
                self.report(
                    {'WARNING'},
                    f"{collection.name}: imported, but mesh min Z is {mins[2]:.3f}; source may not be in rest/ground pose",
                )
            else:
                self.report({'INFO'}, f"{collection.name}: " + ", ".join(parts))
        else:
            self.report({'INFO'}, f"{collection.name}: " + ", ".join(parts))
        return {'FINISHED'}


class NEXTORDER_PT_panel(bpy.types.Panel):
    bl_label = "Next Order"
    bl_idname = "NEXTORDER_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Next Order"

    def draw(self, context):
        layout = self.layout
        layout.operator(NEXTORDER_OT_import_glb.bl_idname, icon='IMPORT')


def menu_import_next_order(self, context):
    self.layout.operator(
        NEXTORDER_OT_import_glb.bl_idname,
        text="Digimon Next Order (.glb)",
    )
