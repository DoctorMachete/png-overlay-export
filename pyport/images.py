"""Compositing and shadows of the .147 script: ShadowKeys, KeyFootprints,
ShadowOf (DrawTinted + ScaleBlur), Compose, AlphaBox.

GDI+ behaviour reproduced (Gdip.Graphics: HighQualityBicubic, PixelOffsetMode
half, CompositingQuality HighQuality, AntiAlias):
- blending is in linear light (gamma 2.2: render_shade.blend);
- drawing a bitmap onto an empty one lowers every partial alpha by one level
  (1..254 -> 0..253): measured on the user's raws (exact on alpha);
- a hard clip (SetClipPath) takes the pixels whose centre is inside the path.
Images are uint8 RGBA arrays (straight alpha) between steps, as GDI+'s
32bppARGB bitmaps are."""
import math, os
import numpy as np, cv2
from PIL import Image
import model as M
import layout as LY
from util import is_number, to_num, round_ahk
from render_shade import blend, premul, pts as _pts

GRP_W, GRP_H, FRAME_PAD = M.GRP_W, M.GRP_H, M.FRAME_PAD


# ------------------------------------------------------------- GDI+ basics
def load(path):
    return np.asarray(Image.open(path).convert('RGBA')).copy()


def t5_size(p, w, h):
    """v0.2.47 (.218): the T5 fit of a w x h image: (canvas w, canvas h, drawn w, drawn h).  The
    width is the target's (960, less the side padding for the drawing); the height is what the
    drawing needs (no transparent band above or below), at most the target's (540)."""
    tw, th = p['target']
    aw = max(1, tw - 2 * p.get('sidepad', 0))
    s = min(aw / w, th / h)
    nw, nh = max(1, int(math.floor(w * s + 0.5))), max(1, int(math.floor(h * s + 0.5)))   # Round() as the script's
    return tw, nh, nw, nh


def t5_finish(cfg, img, out):
    """v0.2.44 (.215): a palette with a target size (e-ink T5): a background (its folder) darkened by
    PalDarken % (RGB x (1 - d), alpha kept), then every layer image fitted into the target (960 x 540),
    centred, aspect kept, resampled on premultiplied alpha (INTER_AREA).  Unchanged otherwise."""
    p = getattr(cfg, 'palette', None)
    if not p or not p.get('target'):
        return img
    import cv2
    img = np.ascontiguousarray(img)
    bgd = os.path.normcase(os.path.abspath(cfg.out_dir('background')))
    if os.path.normcase(os.path.abspath(os.path.dirname(out))) == bgd and p['darken']:
        k = 1 - p['darken'] / 100
        img = img.copy()
        img[..., :3] = np.floor(img[..., :3].astype(np.float32) * k + 0.5).clip(0, 255).astype(np.uint8)
    h, w = img.shape[:2]
    tw, th, nw, nh = t5_size(p, w, h)                   # v0.2.47: 960 wide, as tall as the drawing
    f = img.astype(np.float32)
    a = f[..., 3:4] / 255
    pm = np.concatenate([f[..., :3] * a, f[..., 3:4]], axis=2)
    r = cv2.resize(pm, (nw, nh), interpolation=cv2.INTER_AREA)
    ra = r[..., 3:4]
    rgb = np.where(ra > 0, r[..., :3] * 255 / np.maximum(ra, 1e-6), 0)
    small = np.concatenate([rgb, ra], axis=2)
    small = np.floor(small + 0.5).clip(0, 255).astype(np.uint8)
    canvas = np.zeros((th, tw, 4), np.uint8)
    x0, y0 = (tw - nw) // 2, 0
    canvas[y0:y0 + nh, x0:x0 + nw] = small
    return canvas


def save(img, path):
    Image.fromarray(img, 'RGBA').save(path)


def grey4(img):
    """v0.2.50 (.221): an image in 4 greys and 4 alpha levels (0 / 85 / 170 / 255): grey = luma
    0.299 R + 0.587 G + 0.114 B, each rounded to the nearest level; a transparent pixel is white
    (v0.2.51, the T5 brief: grey 255 where alpha rounds to 0)."""
    f = img.astype(np.float32)
    g = np.floor(0.299 * f[..., 0] + 0.587 * f[..., 1] + 0.114 * f[..., 2] + 0.5)
    gi = np.floor(g / 85 + 0.5).clip(0, 3).astype(np.uint8)
    ai = np.floor(f[..., 3] / 85 + 0.5).clip(0, 3).astype(np.uint8)
    gi[ai == 0] = 3
    return gi, ai


G4_LEVELS = (0, 85, 170, 255)


def grey4_check(cfg, size):
    """v0.2.51 (.222): the T5 brief's check of a 4-grey style: every PNG in its background /
    foreground folders decoded back - palette PNG (colour type 3, bit depth <= 4, <= 16 pure-grey
    entries, alpha from tRNS), no gAMA / iCCP / sRGB / cHRM, not interlaced, every pixel's grey and
    alpha in 0 / 85 / 170 / 255, the T5 size.  Returns (files checked, ['file: why', ...])."""
    import struct, glob
    bad, n = [], 0
    lv = np.array(G4_LEVELS)
    for kind in ('background', 'foreground'):
        for f in sorted(glob.glob(os.path.join(cfg.out_dir(kind), '*.png'))):
            n += 1
            name = os.path.basename(os.path.dirname(f)) + os.sep + os.path.basename(f)
            why = []
            try:
                b = open(f, 'rb').read()
                w, h, bd, ct, _, _, il = struct.unpack('>IIBBBBB', b[16:29])
                i, chunks, plte, trns = 8, [], b'', b''
                while i + 8 <= len(b):
                    ln = struct.unpack('>I', b[i:i + 4])[0]
                    t = b[i + 4:i + 8]
                    chunks.append(t)
                    if t == b'PLTE':
                        plte = b[i + 8:i + 8 + ln]
                    elif t == b'tRNS':
                        trns = b[i + 8:i + 8 + ln]
                    i += 12 + ln
                if ct != 3 or bd > 4:
                    why.append('not a palette PNG of bit depth 1-4 (type %d, depth %d)' % (ct, bd))
                if il:
                    why.append('interlaced')
                odd = [t.decode('latin-1') for t in chunks if t in (b'gAMA', b'iCCP', b'sRGB', b'cHRM')]
                if odd:
                    why.append('has ' + ', '.join(odd))
                ent = [tuple(plte[k:k + 3]) for k in range(0, len(plte), 3)]
                pairs = [e + (trns[k] if k < len(trns) else 255,) for k, e in enumerate(ent)]   # grey + alpha
                if len(ent) > 16 or len(set(pairs)) != len(pairs) or any(not (r == g == bb and r in G4_LEVELS) for r, g, bb in ent):
                    why.append('palette not <= 16 different pure greys of the 4 levels')
                if any(a not in G4_LEVELS for a in trns):
                    why.append('tRNS alpha outside the 4 levels')
                px = np.asarray(Image.open(f).convert('RGBA'))
                if (w, h) != tuple(size):
                    why.append('%d x %d, not %d x %d' % (w, h, size[0], size[1]))
                if not (np.isin(px, lv).all() and (px[..., 0] == px[..., 1]).all() and (px[..., 1] == px[..., 2]).all()):
                    why.append('pixel values outside the 4 levels')
            except Exception as e:                       # noqa: BLE001
                why.append('unreadable (%s)' % e)
            if why:
                bad.append(name + ': ' + '; '.join(why))
    return n, bad


def t5_save(cfg, img, out):
    """v0.2.50 (.221): an e-ink T5 layer image finished (t5_finish) and saved; with PalGrey4 as a
    4-bit palette PNG of 16 entries (4 greys x 4 alpha levels, tRNS), else RGBA as before."""
    img = t5_finish(cfg, img, out)
    p = getattr(cfg, 'palette', None)
    if not (p and p.get('target') and p.get('grey4')):
        return save(img, out)
    gi, ai = grey4(img)
    im = Image.fromarray(gi * 4 + ai, 'P')
    pal, tr = [], []
    for g in range(4):
        for a in range(4):
            pal += [g * 85] * 3
            tr.append(a * 85)
    im.putpalette(pal)
    im.save(out, bits=4, transparency=bytes(tr))


def draw_on_empty(img):
    """Gdip.Draw of img 1:1 onto a new (transparent) bitmap."""
    a = img[..., 3]
    a2 = a - ((a > 0) & (a < 255)).astype(np.uint8)       # partial alpha one level down
    out = img * (a2 > 0)[..., None].astype(np.uint8)      # fully transparent pixels: all 0
    out[..., 3] = a2
    return out


def to_f(img):
    return premul(img)


def to_u8(f):
    a = f[..., 3:4]
    c = np.where(a > 1e-6, f[..., :3] / np.maximum(a, 1e-6), 0)
    return np.clip(np.concatenate([c, a], -1) * 255 + 0.5, 0, 255).astype(np.uint8)


def over_u8(base, top):
    """Gdip.Draw of top 1:1 onto base (source-over, linear light).  v0.2.33: in 8 bits where the
    result is one of the two pixels (top empty: base; top opaque or base empty: top - the float
    round trip gives those bytes back unchanged), the float blend only on the pixels where a
    partly transparent top meets a drawn base.  Same bytes as converting both whole images."""
    ta, da = top[..., 3], base[..., 3]
    m = ta > 0
    out = base.copy()
    if not m.any():
        return out
    plain = m & ((ta == 255) | (da == 0))
    out[plain] = top[plain]
    mix = m & ~plain
    if mix.any():
        d = to_f(base[mix])
        blend(d, to_f(top[mix]))
        out[mix] = to_u8(d)
    return out


def fill_coverage(polys, w, h, ss=4):
    """Antialiased coverage (0..1) of polygons in pixel space, winding fill, supersampled."""
    cov = np.zeros((h * ss, w * ss), np.uint8)
    pl = [np.round((np.asarray(p, np.float64) * ss - 0.5) * 16).astype(np.int32) for p in polys]
    if pl:
        cv2.fillPoly(cov, pl, 255, lineType=cv2.LINE_8, shift=4)
    # the mean of each ss x ss block (an area resize by a whole factor is exactly that)
    return cv2.resize(cov.astype(np.float32), (w, h), interpolation=cv2.INTER_AREA) / 255


def clip_mask(polys, w, h):
    """The pixels whose centre lies inside the polygons (a GDI+ clip region)."""
    m = np.zeros((h, w), np.uint8)
    pl = [np.round((np.asarray(p, np.float64) - 0.5) * 16).astype(np.int32) for p in polys]
    if pl:
        cv2.fillPoly(m, pl, 1, lineType=cv2.LINE_8, shift=4)
    return m.astype(bool)


def resize_premul(img, w, h):
    """Gdip.Draw scaled onto a new bitmap: HighQualityBicubic on premultiplied pixels."""
    im = Image.fromarray(img, 'RGBA').resize((w, h), Image.BICUBIC)
    return draw_on_empty(np.asarray(im).copy())


def alpha_box(img, step=4):
    """Gdip.AlphaBox: the box of every non-transparent pixel, sampled on a grid and grown by
    the step; None for a blank image."""
    h, w = img.shape[:2]
    a = img[::step, ::step, 3] > 0
    if not a.any():
        return None
    ys, xs = np.nonzero(a)
    x1, x2, y1, y2 = xs.min() * step, xs.max() * step, ys.min() * step, ys.max() * step
    return {"x1": max(0, x1 - step), "y1": max(0, y1 - step),
            "x2": min(w - 1, x2 + step), "y2": min(h - 1, y2 + step)}


# ---------------------------------------------------------------- the keys
def shadow_keys(cfg, doc, L, shapes, skip_trans=False, with_warp=False):
    """ShadowKeys: the painted keys of layer L as dicts x, y, w, h, rot (+ sil: the outline of
    its Render shape; + grid: its Legend 3D grid when with_warp)."""
    out = []
    roles = LY.load_cap_roles(cfg, doc, [])[0] if cfg.key_style == "render" else {}
    centre_x = M.keys_mid_x(doc, L["node"])     # .186
    sils = {}
    for ki, key in enumerate(M.index_keys(doc, L["id"])):
        if M.eff_fill(doc, key) == "NONE":
            continue
        pc = M.key_paint_cell(doc, key)
        kg, pg = M.geo(key), M.geo(pc)
        if kg is None or pg is None:
            continue
        is_child = pc is not key
        rot = M.style_get(pc.get("style"), "rotation", "")
        if not is_number(rot):
            rot = M.style_get(key.get("style"), "rotation", "0")
        k = {"x": kg["x"] + (pg["x"] if is_child else 0), "y": kg["y"] + (pg["y"] if is_child else 0),
             "w": pg["w"], "h": pg["h"], "rot": to_num(rot) if is_number(rot) else 0, "pos": M.pos_name(ki)}
        rn = M.style_get(key.get("style"), "keyRole", "")
        shp, flip = "", False
        tall = kg["h"] > kg["w"] * 1.2
        if roles and rn in roles:
            if skip_trans and LY.cap_transparent(roles[rn]):
                continue
            shp = LY.render_shape_of(cfg, roles[rn], LY.render_pos_shape(cfg, M.pos_name(ki), tall))
            flip = LY.render_quarter(shp) and (kg["x"] + kg["w"] / 2 > centre_x)
            sk = shp + ("|m" if flip else "")
            if sk not in sils:
                p = [list(q) for q in shapes.src(shp)["sil"]]
                if flip:
                    for q in p:
                        q[0] = 25 - q[0]
                sils[sk] = p
            k["sil"] = sils[sk]
        if with_warp:
            if shp == "" and cfg.key_style == "render":
                shp = LY.render_pos_shape(cfg, M.pos_name(ki), tall) or cfg.render_shape
                flip = LY.render_quarter(shp) and (kg["x"] + kg["w"] / 2 > centre_x)
            k["shape"], k["flip"] = shp or "real", flip
        out.append(k)
    return out


def _round_rect(x, y, w, h, r, seg=16):
    """Gdip.RoundPath as a polygon (four 90-degree arcs)."""
    if r <= 0:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    d = 2 * r
    out = []
    for (ax, ay, start) in ((x, y, 180), (x + w - d, y, 270), (x + w - d, y + h - d, 0), (x, y + h - d, 90)):
        for i in range(seg + 1):
            t = math.radians(start + 90 * i / seg)
            out.append((ax + r + r * math.cos(t), ay + r + r * math.sin(t)))
    return out


def key_footprints(cfg, keys, raw_w, raw_h, sx, sy):
    """KeyFootprints: the keys' outlines as polygons in the composite's pixels, or None when
    the raw is not the size the page frame gives."""
    kx, ky = raw_w / (GRP_W + 2 * FRAME_PAD), raw_h / (GRP_H + 2 * FRAME_PAD)
    s = cfg.scale
    if abs(kx - s) > s * 0.03 or abs(ky - s) > s * 0.03:
        return None
    rf = 0.1 if cfg.caps_like() else 0.2
    ins = max(0, to_num(cfg.sh_keyinset)) if is_number(cfg.sh_keyinset) else (0.6 if cfg.caps_like() else 0.25)
    polys = []
    for k in keys:
        cx = (k["x"] + FRAME_PAD + k["w"] / 2) * kx - sx
        cy = (k["y"] + FRAME_PAD + k["h"] / 2) * ky - sy
        if "sil" in k:
            pw, ph, inset = k["w"] * kx, k["h"] * ky, ins * kx
            fx, fy = max(0, pw - 2 * inset) / pw, max(0, ph - 2 * inset) / ph
            p = [((q[0] / 25 - 0.5) * pw * fx, (q[1] / 25 - 0.5) * ph * fy) for q in k["sil"]]
        else:
            pw, ph = max(1, (k["w"] - 2 * ins) * kx), max(1, (k["h"] - 2 * ins) * ky)
            p = _round_rect(-pw / 2, -ph / 2, pw, ph, min(pw, ph) * rf)
        a = math.radians(k["rot"])
        ca, sa = math.cos(a), math.sin(a)
        polys.append([(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in p])
    return polys


# ----------------------------------------------------------------- shadows
def scale_blur(img, radius):
    """Gdip.ScaleBlur: shrink by k and grow back, twice."""
    h, w = img.shape[:2]
    k = max(2, round_ahk(radius * 0.85))
    cur = img
    for _ in range(2):
        small = resize_premul(cur, max(1, w // k), max(1, h // k))
        cur = resize_premul(small, w, h)
    return cur


def shadow_of(cfg, img, dx, dy):
    """ShadowOf: img's alpha, offset by dx, dy, tinted the shadow colour at its opacity, blurred."""
    h, w = img.shape[:2]
    c = cfg.sh_colour
    rgb = [int(c[i:i + 2], 16) for i in (0, 2, 4)]
    t = np.zeros_like(img)
    a = np.floor(img[..., 3].astype(np.float64) * (cfg.sh_opacity / 100) + 0.5).astype(np.uint8)
    t[..., 3] = a
    t[..., :3] = rgb
    sh = np.zeros_like(img)
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    sh[yd, xd] = t[ys, xs]
    sh = draw_on_empty(sh)
    if cfg.sh_blur > 0:
        sh = scale_blur(sh, cfg.sh_blur)
    return sh


def shadow_offset(cfg):
    rad = cfg.sh_angle * 3.14159265358979 / 180
    return round_ahk(cfg.sh_dist * math.cos(rad)), round_ahk(cfg.sh_dist * math.sin(rad))


def shadow_pad(cfg):
    dx, dy = shadow_offset(cfg)
    p = getattr(cfg, 'palette', None)
    if p and p.get('target') and cfg.sh_opacity <= 0:   # v0.2.45: T5 without a shadow - no margin
        return 0, 0
    return max(0, math.ceil(dx + 3 * cfg.sh_blur)), max(0, math.ceil(dy + 3 * cfg.sh_blur))


# ----------------------------------------------------------------- compose
def compose(cfg, base, overlay, box, pad_r, pad_b, shadow=True, keys=None, rings=None, draw_rings=None):
    """Compose: base (and overlay over it) cropped to box, on a canvas padR x padB larger,
    with the shadow underneath.  base/overlay: uint8 RGBA arrays (overlay may be None).
    keys: ShadowKeys for the full-key shadow.  rings: Render ring items, drawn by
    draw_rings(premultiplied canvas, items, kx, ky, sx, sy).  Returns the uint8 image."""
    sx, sy = box["x1"], box["y1"]
    w, h = box["x2"] - sx + 1, box["y2"] - sy + 1
    cw, ch = w + pad_r, h + pad_b
    raw_h, raw_w = base.shape[:2]

    flat = np.zeros((ch, cw, 4), np.uint8)
    flat[:h, :w] = base[sy:sy + h, sx:sx + w]
    flat = draw_on_empty(flat)
    if rings and draw_rings:
        rkx, rky = raw_w / (GRP_W + 2 * FRAME_PAD), raw_h / (GRP_H + 2 * FRAME_PAD)
        s = cfg.scale
        if abs(rkx - s) <= s * 0.03 and abs(rky - s) <= s * 0.03:
            f = to_f(flat)
            draw_rings(f, rings, rkx, rky, sx, sy)
            flat = to_u8(f)
    if overlay is not None:
        top = np.zeros_like(flat)
        top[:h, :w] = overlay[sy:sy + h, sx:sx + w]
        flat = over_u8(flat, top)

    kpolys = key_footprints(cfg, keys, raw_w, raw_h, sx, sy) if (shadow and keys) else None
    shad = solid = None
    if shadow:
        dx, dy = shadow_offset(cfg)
        shad = shadow_of(cfg, flat, dx, dy)
        if kpolys:
            full = draw_on_empty(flat)
            cov = fill_coverage(kpolys, cw, ch)
            black = np.zeros_like(full)
            black[..., 3] = np.round(cov * 255).astype(np.uint8)
            full = over_u8(full, black)
            solid = shadow_of(cfg, full, dx, dy)

    if solid is not None:
        out = draw_on_empty(solid)
        m = clip_mask(kpolys, cw, ch)
        out[m] = shad[m]
    elif shad is not None:
        out = draw_on_empty(shad)
    else:
        out = np.zeros_like(flat)
    return over_u8(out, flat)
