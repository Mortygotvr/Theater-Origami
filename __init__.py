"""Theater Origami: a layered drawing (PSD, Inkscape SVG, PNG layers) becomes a 2D
avatar for Theater Puppet. The layers' names say what each part is
(STANDARD.md); Save Template gives a PSD with every layer named."""

# Already loaded once: this is Reload Scripts (F3), so the other files reload too
_reloading = "bpy" in locals()

import bpy

from . import layered
from . import psd_write
from . import make2d

if _reloading:
    import importlib
    for _module in (layered, psd_write, make2d):
        importlib.reload(_module)

CLASSES = make2d.CLASSES


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
