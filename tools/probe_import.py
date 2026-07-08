import sys

import bpy


def main():
    if "--" not in sys.argv or len(sys.argv[sys.argv.index("--") + 1:]) < 2:
        raise SystemExit("usage: blender --background --python tools/probe_import.py -- ADDON_PARENT model.glb")
    addon_parent, glb_path = sys.argv[sys.argv.index("--") + 1: sys.argv.index("--") + 3]
    sys.path.insert(0, addon_parent)
    import next_order_importer

    try:
        next_order_importer.register()
    except ValueError as exc:
        if "already registered" not in str(exc):
            raise

    from next_order_importer.importer import import_next_order_glb

    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    collection, objects, actions, baked, bounds, hidden_helpers = import_next_order_glb(
        bpy.context,
        glb_path,
        bake_cubic=True,
    )
    print(f"IMPORT_OK collection={collection.name} objects={len(objects)} actions={len(actions)} baked={baked} hidden={hidden_helpers}")
    for obj in objects:
        print(f"OBJ {obj.name} type={obj.type} parent={obj.parent.name if obj.parent else None}")
    if bounds:
        mins, maxs = bounds
        print(f"BOUNDS min={tuple(round(v, 6) for v in mins)} max={tuple(round(v, 6) for v in maxs)}")


if __name__ == "__main__":
    main()
