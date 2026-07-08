bl_info = {
    "name": "Next Order Importer",
    "author": "Codex, Shanalotte",
    "version": (0, 1, 0),
    "blender": (4, 5, 0),
    "category": "Import-Export",
    "description": "Import Digimon World: Next Order extractor GLBs without New Century axis conversion",
}

from .importer import (
    NEXTORDER_OT_import_glb,
    NEXTORDER_PT_panel,
    menu_import_next_order,
)


classes = (
    NEXTORDER_OT_import_glb,
    NEXTORDER_PT_panel,
)


def register():
    import bpy

    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_import_next_order)


def unregister():
    import bpy

    bpy.types.TOPBAR_MT_file_import.remove(menu_import_next_order)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
