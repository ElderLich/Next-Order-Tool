# Next Order Importer

Standalone Blender addon for importing Digimon World: Next Order `model.glb`
files exported by the local Next Order extractor.

The Time Stranger/New Century importer can read these GLBs, but its NC-oriented
axis and root rebuild path is wrong for Next Order. For example, `f030`
imports with the mesh roughly grounded through Blender's normal glTF importer,
but the NC path bakes the mesh with `min Z ~= -2.257` and the model appears
sideways or under the floor.

This addon keeps the Next Order GLB convention intact:

- imports with Blender's normal glTF bind-pose behavior;
- does not run the New Century axis/root conversion;
- pre-bakes glTF `CUBICSPLINE` transform animation to exact 30 fps `LINEAR`
  keys before Blender sees it, avoiding Blender Bezier reconstruction jitter;
- groups the imported objects in a `NextOrder_<code>` collection;
- hides common non-skinned Unity helper meshes such as `Icosphere` by default;
- preserves weapons and props such as Beelzemon's Berenjena and Behemoth.

## Install

Copy or symlink the `next_order_importer` folder into Blender's addon directory, or
install the repository as a zip from Blender:

```text
Edit > Preferences > Add-ons > Install...
```

Enable:

```text
Import-Export: Next Order Importer
```

## Usage

Use either path:

```text
File > Import > Digimon Next Order (.glb)
```

or:

```text
3D View > Sidebar (N) > Next Order > Import Next Order GLB
```

Pick a Next Order extractor output such as:

```text
D:\Digimon Modding\Programs\Next Order Extractor\Output\f030\model.glb
```

The imported collection should remain upright/grounded. If you need to convert
the model to Time Stranger `.geom`, use this importer as the clean Blender-side
source and do the Time Stranger material/export work separately.

## CI Package

GitHub Actions validates the Python syntax and builds an installable addon zip
on every push and pull request:

```text
next_order_importer.zip
```

Download it from the workflow artifact, then install that zip in Blender through:

```text
Edit > Preferences > Add-ons > Install...
```

Tagged releases named like `v1.0.0` also attach the zip to the GitHub Release.

## Why This Exists

Next Order GLBs and New Century GLBs are both Unity-origin files, but their
armature/root conventions differ. The NC importer has to rebuild a DSTS-ready
`Geom` armature, while Next Order files already import into Blender with an
identity object convention. Applying the NC rebuild to Next Order models rotates
and bakes the mesh into the wrong space.

The first target case is:

```text
f030 / f035 - Beelzemon with Berenjena and Behemoth
```

The bike and gun are legitimate model parts for this source and are not removed.
