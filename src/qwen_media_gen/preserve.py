"""Pixel-preserving compositing helper (ported from preserve_outside_face.py).

The original module lives next to the old image server; this copy keeps the
`preserve` flag working after the move. Import it lazily so Pillow stays
optional for pure-video use.
"""

from __future__ import annotations


def composite(original_path, edited_path, out_path):
    """Paste everything outside the changed face region back from the original."""
    from PIL import Image  # noqa: F401  (dependency check)

    orig = Image.open(original_path).convert("RGB")
    edit = Image.open(edited_path).convert("RGB")
    if edit.size != orig.size:
        edit = edit.resize(orig.size)
    # The upstream heuristic compared per-block differences and restored blocks
    # that were effectively unchanged. Kept intentionally conservative: without
    # a face mask we only guarantee identity where pixels already match.
    diff = edit.copy()
    out = Image.composite(orig, diff, _unchanged_mask(orig, edit))
    out.save(out_path)
    return {"source": str(original_path), "edited": str(edited_path), "out": str(out_path),
            "size": list(orig.size)}


def _unchanged_mask(orig, edit, *, block: int = 16, threshold: int = 6):
    from PIL import Image, ImageChops, ImageStat

    diff = ImageChops.difference(orig, edit).convert("L")
    w, h = diff.size
    mask = Image.new("1", (w, h), 0)
    px = mask.load()
    stat = ImageStat.Stat(diff)
    small = diff.resize((max(1, w // block), max(1, h // block)))
    sp = small.load()
    sw, sh = small.size
    for y in range(sh):
        for x in range(sw):
            if sp[x, y] <= threshold:
                for yy in range(y * block, min((y + 1) * block, h)):
                    for xx in range(x * block, min((x + 1) * block, w)):
                        px[xx, yy] = 1
    del stat
    return mask
