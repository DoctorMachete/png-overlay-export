"""v0.2.37 (.207): screen palettes for draw.io-style layouts ([layout.<name>] Palette=eink | oled).

Applied to every page a draw.io layout draws (background, foreground, cheat sheet, legend), after
the effects and before the fonts are normalised; the source is never changed.  The script's twin
is PalApply / PalResolve (same rules, same rounding: floor(x + 0.5)).

  every cell (combo bubbles and list boxes excepted: they keep the layout's combo look):
    glass, shadow, textShadow off; gradientColor none
    fillColor / labelBackgroundColor   -> pal_fill   (role colour from the preset / PalRoles wins)
    strokeColor / labelBorderColor     -> pal_stroke (e-ink: one border for all; OLED: the key's hue)
    fontColor                          -> text (title cells: title), set on every cell with text
    html: color / <font color> -> text, background-color -> pal_fill, text-shadow -> none
    embedded pictures: each colour mixed ink..paper by its brightness (light-only icons: all ink)
  A key cell (keyRole) without fillColor / strokeColor counts as draw.io's default white / black.
"""
import base64
import io
import math
import re
import urllib.parse

import capkeys as CK
import combo_pics as CP
import model as M

# v0.2.40 (.210): combo bubble / list box borders half as wide (combo_bw, pages.cap_combo_style);
# badges (cells of a badge's size, capkeys' rule) and cells drawn with strokeWidth=0 get no border.
# v0.2.39 (.209): every role's key opaque in the paper colour (e-ink white, OLED black) unless PalRoles
# gives it a colour - KeyPeek stacks layers, so a see-through key would show the layer below; a
# TRNSPRNT key keeps its own opacity=0.  'other' = what non-role fills become (OLED: paper).
PRESETS = {
    'eink': {'mode': 'light', 'text': '#000000', 'title': '#555555', 'ink': '#000000', 'paper': '#FFFFFF',
             'border': '#777777', 'bw': '1', 'uniform': True, 'other': 'map', 'roles': {}, 'combo_bw': 0.5},
    # v0.2.44 (.215): e-ink as above, for a LilyGo T5 (960 x 540): every layer PNG fitted into
    # 960 x 540 and the backgrounds darkened by PalDarken % here (the device can't afford it live)
    'eink_t5': {'mode': 'light', 'text': '#000000', 'title': '#555555', 'ink': '#000000', 'paper': '#FFFFFF',
                'border': '#777777', 'bw': '1', 'uniform': True, 'other': 'map', 'roles': {}, 'combo_bw': 0.5,
                'target': (960, 540)},
    'oled': {'mode': 'dark', 'text': '#E0E0E0', 'title': '#BDBDBD', 'ink': '#E0E0E0', 'paper': '#000000',
             'border': '#555555', 'bw': '1', 'uniform': True, 'other': 'paper', 'roles': {}, 'combo_bw': 0.5},
}
# v0.2.41 (.211): PalBorders=ROLE=style;... - a border style per role on the generated key borders
# (fg-b cells carry palRole=).  dashPattern counts in stroke widths (draw.io).
BORDER_STYLES = {
    'solid': {},
    'dashed': {'dashed': '1', 'dashPattern': '4 3'},
    'dotted': {'dashed': '1', 'dashPattern': '1 2'},
    'longdash': {'dashed': '1', 'dashPattern': '9 4'},
    'dashdot': {'dashed': '1', 'dashPattern': '6 3 1 3'},
    'thick': {'strokeWidth': '2'},
    'thin': {'strokeWidth': '0.5'},
    'none': {'strokeColor': 'none'},
}
PAL_KEYS = ('Palette', 'PalText', 'PalTitle', 'PalInk', 'PalPaper', 'PalBorder', 'PalBorderWidth', 'PalRoles',
            'PalBorders', 'PalDarken', 'PalSidePad', 'PalShadow', 'PalGrey4')


def _hex(c):
    c = (c or '').strip().lstrip('#')
    if re.fullmatch(r'[0-9a-fA-F]{3}', c):
        c = ''.join(ch * 2 for ch in c)
    return '#' + c.upper() if re.fullmatch(r'[0-9a-fA-F]{6}', c) else ''


def _col(c):
    """A PalRoles colour: none (transparent) or #RRGGBB; '' when neither."""
    return 'none' if (c or '').strip().lower() in ('none', 'transparent') else _hex(c)


def _r(x):
    return int(math.floor(x + 0.5))


def resolve(lay):
    """The layout's palette (a dict) or None: preset + PalText / … overrides + PalRoles lines."""
    name = (lay.get('Palette') or '').strip().lower().replace('-', '').replace(' ', '')
    if name not in PRESETS:
        return None
    p = dict(PRESETS[name])
    p['name'], p['roles'] = name, {k.upper(): (v, '') for k, v in PRESETS[name]['roles'].items()}
    for k, f in (('PalText', 'text'), ('PalTitle', 'title'), ('PalInk', 'ink'), ('PalPaper', 'paper'),
                 ('PalBorder', 'border')):
        h = _hex(lay.get(k, ''))
        if h:
            p[f] = h
    dk = (lay.get('PalDarken') or '').strip()          # v0.2.44: the backgrounds' darkening, % (T5)
    p['darken'] = max(0, min(100, int(float(dk)))) if re.fullmatch(r'\d+(\.\d+)?', dk) else 40
    p['shadow'] = (lay.get('PalShadow') or '').strip() == '1'   # v0.2.46: e-ink drop shadow
    p['grey4'] = (lay.get('PalGrey4') or '').strip() == '1'     # v0.2.50: T5 in 4 greys
    sp = (lay.get('PalSidePad') or '').strip()         # v0.2.45: T5, px left free at each side (of 960)
    p['sidepad'] = max(0, min(100, int(float(sp)))) if re.fullmatch(r'\d+(\.\d+)?', sp) else 0
    bw = (lay.get('PalBorderWidth') or '').strip()
    if re.fullmatch(r'\d+(\.\d+)?', bw):
        p['bw'] = bw
    p['borders'] = {}
    for part in (lay.get('PalBorders') or '').split(';'):
        if '=' in part:
            rn, v = part.split('=', 1)
            v = v.strip().lower()
            if rn.strip() and v in BORDER_STYLES:
                p['borders'][rn.strip().upper()] = v
    for part in (lay.get('PalRoles') or '').split(';'):         # NAME=#fill[/#border]
        if '=' not in part:
            continue
        rn, v = part.split('=', 1)
        f, _, b = v.partition('/')
        if rn.strip():
            p['roles'][rn.strip().upper()] = (_col(f), _hex(b))
    return p


def sig(p):
    """The style tag's part: changes mark every layer to export again."""
    if not p:
        return ''
    roles = ','.join(k + ':' + f + ('/' + b if b else '') for k, (f, b) in sorted(p['roles'].items()))
    bords = ','.join(k + '=' + v for k, v in sorted(p['borders'].items()) if v != 'solid')
    t5 = (':t%dx%d:d%d:fh' % (p['target'] + (p['darken'],))) if p.get('target') else ''   # v0.2.47 :fh, free height
    if p.get('target') and p['sidepad']:
        t5 += ':p%d' % p['sidepad']                    # v0.2.45
    if p['name'] in ('eink', 'eink_t5') and p['shadow']:
        t5 += ':sh1'                                    # v0.2.46
    elif p['name'] == 'eink_t5':
        t5 += ':ns'
    if p.get('target') and p['grey4']:
        t5 += ':g4'                                     # v0.2.50
    return ('/pal4:' + p['name'] + ':cb' + str(p['combo_bw']) + ':' + ','.join(p[k] for k in ('text', 'title', 'ink', 'paper', 'border'))
            + ':' + p['bw'] + ':' + roles + (':b' + bords if bords else '') + t5)


# ------------------------------------------------------------------- colours
def rgb_of(tok):
    """A CSS / SVG colour token -> (r, g, b), or None (none, transparent, url(), var() ...)."""
    t = (tok or '').strip().lower()
    if t in ('default', 'white'):
        return (255, 255, 255)
    if t in ('black', 'currentcolor'):
        return (0, 0, 0)
    m = re.fullmatch(r'#([0-9a-f]{3,8})', t)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = ''.join(ch * 2 for ch in h[:3])
        elif len(h) in (6, 8):
            h = h[:6]
        else:
            return None
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.fullmatch(r'rgba?\(\s*([\d.]+)%?[\s,]+([\d.]+)%?[\s,]+([\d.]+)%?.*\)', t)
    if m:
        return tuple(max(0, min(255, _r(float(x)))) for x in m.groups())
    if t in CP._NAMED:
        v = CP._NAMED[t]
        return ((v >> 16) & 255, (v >> 8) & 255, v & 255)
    return None


def lum(c):
    return (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255


def hx(c):
    return '#%02X%02X%02X' % tuple(c)


def hsl(c):
    r, g, b = (x / 255 for x in c)
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2
    d = mx - mn
    if d == 0:
        return 0.0, 0.0, l
    s = d / (1 - abs(2 * l - 1))
    if mx == r:
        h = ((g - b) / d) % 6
    elif mx == g:
        h = (b - r) / d + 2
    else:
        h = (r - g) / d + 4
    return h * 60, s, l


def from_hsl(h, s, l):
    c = (1 - abs(2 * l - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = l - c / 2
    k = int(h // 60) % 6
    r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][k]
    return tuple(_r((v + m) * 255) for v in (r, g, b))


def chroma(c):
    """How colourful c is (0 grey .. 1 pure): HSL saturation times what lightness leaves of it."""
    h, s, l = hsl(c)
    return s * (1 - abs(2 * l - 1))


def _chromatic(c):
    return chroma(c) >= 0.06


def map_fill(p, c):
    """A fill colour (r, g, b) through the palette (no role); 'none' when the preset clears them."""
    if p['other'] == 'paper':
        return p['paper']
    if p['mode'] == 'light':
        v = _r((0.80 + 0.20 * lum(c)) * 15) * 17
        return '#%02X%02X%02X' % (v, v, v)
    if _chromatic(c):                       # the same hue, dark; as colourful as the original
        h, s, l = hsl(c)
        return hx(from_hsl(h, min(0.65, chroma(c) * 1.1), 0.20))
    v = _r((0.06 + 0.24 * (1 - lum(c))) * 255)            # greys: light -> dark
    return '#%02X%02X%02X' % (v, v, v)


def pal_fill(p, tok, role):
    if role and role.upper() in p['roles'] and p['roles'][role.upper()][0]:
        return p['roles'][role.upper()][0]
    c = rgb_of(tok)
    return tok if c is None else map_fill(p, c)


def pal_stroke(p, tok, fill_tok, role):
    if role and role.upper() in p['roles'] and p['roles'][role.upper()][1]:
        return p['roles'][role.upper()][1]
    if p['uniform']:
        return p['border']
    c = rgb_of(fill_tok)
    if c is not None and _chromatic(c):
        h, s, l = hsl(c)
        return hx(from_hsl(h, min(0.65, chroma(c) * 1.1), 0.50))
    return p['border']


def mix(p, c, dark):
    """A picture colour: ink..paper by its brightness (dark pictures), else ink."""
    ink, paper = rgb_of(p['ink']), rgb_of(p['paper'])
    if not dark:
        return ink
    t = lum(c)
    return tuple(_r(ink[i] + (paper[i] - ink[i]) * t) for i in range(3))


# ------------------------------------------------------------------- style
def sget(st, k):
    m = re.search(r'(?:^|;)' + re.escape(k) + r'=([^;]*)', st)
    return m.group(1) if m else None


def sset(st, k, v):
    if sget(st, k) is not None:
        return re.sub(r'((?:^|;)' + re.escape(k) + r'=)[^;]*', lambda m: m.group(1) + v, st, count=1)
    if st and not st.endswith(';'):
        st += ';'
    return st + k + '=' + v + ';'


def _style_has(st, word):
    return any(part.strip() == word for part in st.split(';'))


_TOK = r'(light-dark\((?:[^()]|\([^()]*\))*\)|rgba?\([^)]*\)|#[0-9a-fA-F]{3,8}|[a-zA-Z]+)'


def _keep_tok(t):
    low = t.lower()
    return (low in ('transparent', 'inherit', 'initial', 'unset', 'none', 'currentcolor')
            or re.fullmatch(r'rgba\([^)]*[,/]\s*0(\.0*)?\s*\)', low) is not None)


def fix_html(p, v, text):
    v = re.sub(r'(?<![-\w])(color\s*:\s*)' + _TOK,
               lambda m: m.group(0) if _keep_tok(m.group(2)) else m.group(1) + text, v)
    v = re.sub(r'(?i)(<font\b[^>]*?\scolor\s*=\s*)(["\'])[^"\']*\2', lambda m: m.group(1) + '"' + text + '"', v)

    def bg(m):
        t = m.group(2)
        if _keep_tok(t):
            return m.group(0)
        c = rgb_of(t)
        if c is None:                                   # light-dark(a, b): the light one
            mm = re.search(r'light-dark\(\s*(rgba?\([^)]*\)|#[0-9a-fA-F]+|[a-zA-Z]+)', t)
            c = rgb_of(mm.group(1)) if mm else None
        if c is None:
            return m.group(0)
        f = map_fill(p, c)
        return m.group(1) + ('transparent' if f == 'none' else f)
    v = re.sub(r'(?<![-\w])(background-color\s*:\s*)' + _TOK, bg, v)
    v = re.sub(r'(?i)text-shadow\s*:\s*[^;"]*', 'text-shadow: none', v)
    return v


def recolor_image_style(p, st):
    """The style's embedded picture mixed ink..paper (or all ink); unchanged when not embedded."""
    m = re.search(r'(^|;)image=data:image/([a-zA-Z0-9.+-]+),([^;]*)', st)
    if not m:
        return st
    kind, payload = m.group(2).lower(), m.group(3)
    try:
        raw = base64.b64decode(payload, validate=True)
    except Exception:
        raw = urllib.parse.unquote_to_bytes(payload)
    try:
        if kind.startswith('svg'):
            new, mime = recolor_svg(p, raw.decode('utf-8', 'replace')).encode('utf-8'), 'svg+xml'
        else:
            new, mime = recolor_raster(p, raw), 'png'
    except Exception:
        return st
    return (st[:m.start()] + m.group(1) + 'image=data:image/' + mime + ','
            + base64.b64encode(new).decode('ascii') + st[m.end():])


def svg_dark(svg):
    """True when the SVG has a dark colour (or none at all: drawn in the default black)."""
    keep = [(k.start(), k.end()) for k in CP._KEEP_RX.finditer(svg)]
    seen = False
    for m in CP._COLOR_RX.finditer(svg):
        if any(a <= m.start() < b for a, b in keep):
            continue
        c = rgb_of(m.group(2))
        if c is None:
            continue
        seen = True
        if lum(c) < 0.5:
            return True
    return not seen


def recolor_svg(p, svg):
    svg = CP.freeze_mask_paint(svg)
    dark = svg_dark(svg)
    keep = [(k.start(), k.end()) for k in CP._KEEP_RX.finditer(svg)]

    def rep(m):
        if any(a <= m.start() < b for a, b in keep):
            return m.group(0)
        c = rgb_of(m.group(2))
        if c is None:
            return m.group(0)
        a = CP._alpha_of(m.group(2))
        n = mix(p, c, dark)
        new = ('rgba(%d,%d,%d,%s)' % (n + (a[1:],))) if a.startswith('r') else hx(n).lower() + (a[1:] if a else '')
        return m.group(1) + new
    out = CP._COLOR_RX.sub(rep, svg)
    m = re.search(r'(?i)<svg\b[^>]*>', out)
    if m and not re.search(r'(?i)\sfill\s*=', m.group(0)):
        tag = re.sub(r'(?i)^<svg\b', '<svg fill="%s"' % hx(mix(p, (0, 0, 0), dark)).lower(), m.group(0), count=1)
        out = out[:m.start()] + tag + out[m.end():]
    return out


def recolor_raster(p, data):
    import numpy as np
    from PIL import Image
    im = np.asarray(Image.open(io.BytesIO(data)).convert('RGBA')).astype(np.float64)
    a = im[..., 3]
    L = (0.2126 * im[..., 0] + 0.7152 * im[..., 1] + 0.0722 * im[..., 2]) / 255
    dark = bool(((a >= 128) & (L < 0.5)).any())
    ink, paper = np.array(rgb_of(p['ink']), float), np.array(rgb_of(p['paper']), float)
    t = L[..., None] if dark else np.zeros_like(L)[..., None]
    rgb = np.floor(ink + (paper - ink) * t + 0.5)
    out = np.dstack([rgb, a]).clip(0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(out, 'RGBA').save(buf, 'PNG')
    return buf.getvalue()


def fix_style(p, st, has_text, title, inherited=None, badge=False):
    """inherited: the keyRole of the cell's parent group (v0.2.38: a grouped key's drawn cell often
    has none of its own); it colours only a fill the cell has."""
    role = sget(st, 'keyRole')
    keycell = role is not None and not _style_has(st, 'group') and not _style_has(st, 'text')
    if role is None:
        role = inherited
    for k, v in (('glass', '0'), ('shadow', '0')):
        if sget(st, k) is not None:
            st = sset(st, k, v)
    if sget(st, 'textShadow') is not None:
        st = sset(st, 'textShadow', '0')
    if sget(st, 'gradientColor') not in (None, 'none'):
        st = sset(st, 'gradientColor', 'none')
    fill0 = sget(st, 'fillColor')
    if fill0 is None and keycell:
        fill0 = 'default'
    if fill0 is not None and fill0 != 'none':
        st = sset(st, 'fillColor', pal_fill(p, fill0, role))
    lb = sget(st, 'labelBackgroundColor')
    if lb not in (None, 'none', 'default'):
        st = sset(st, 'labelBackgroundColor', pal_fill(p, lb, None))
    sc = sget(st, 'strokeColor')
    if sc is None and keycell:
        sc = 'default'
    sw0 = sget(st, 'strokeWidth')                    # v0.2.40 (.210): no border stays none, badges have none
    try:
        zero = sw0 is not None and float(sw0) == 0
    except ValueError:
        zero = False
    if sc is not None and sc != 'none' and (badge or zero):
        st = sset(st, 'strokeColor', 'none')
    elif sc is not None and sc != 'none':
        st = sset(st, 'strokeColor', pal_stroke(p, sc, fill0, role))
        if p['uniform'] and p['bw']:
            st = sset(st, 'strokeWidth', p['bw'])
    lbc = sget(st, 'labelBorderColor')
    if lbc not in (None, 'none', 'default'):
        st = sset(st, 'labelBorderColor', pal_stroke(p, lbc, None, None))
    if has_text or sget(st, 'fontColor') is not None:
        st = sset(st, 'fontColor', p['title'] if title else p['text'])
    if 'image=data:' in st:
        st = recolor_image_style(p, st)
    return st


def with_roles(p, roles):
    """p with every role of the roles tab (LoadRoles' roles) that PalRoles leaves out in the
    paper colour (v0.2.39: opaque; v0.2.38 made them transparent), with p's border."""
    q = dict(p)
    q['roles'] = dict(p['roles'])
    for rn in roles:
        k = rn.upper()
        if k not in q['roles']:
            q['roles'][k] = (p['paper'], p['border'])
    return q


def apply(p, out, title_ids=(), src=None):
    """Palette p over every cell of page document out (lxml tree); src = the source document,
    whose roles tab gives the roles the preset has no colour for."""
    if not p:
        return
    if src is not None:
        import layout as LY
        p = with_roles(p, LY.load_roles(src, [])[0])
    title_ids = set(title_ids)
    group_role = {}
    for c in out.iter('mxCell'):
        st = c.get('style') or ''
        if _style_has(st, 'group') and sget(st, 'keyRole') is not None:
            group_role[c.get('id') or ''] = sget(st, 'keyRole')
    for c in out.iter('mxCell'):
        cid = c.get('id') or ''
        if cid.startswith('fg-c') or cid.startswith('fg-list-'):
            continue
        title = cid in title_ids
        text = p['title'] if title else p['text']
        v = c.get('value')
        if v:
            c.set('value', fix_html(p, v, text))
        st = c.get('style')
        if st:
            badge = CK._badge_sized(M.geo(c)) and not CK._not_badge_style(st)
            st = fix_style(p, st, bool((v or '').strip()), title, group_role.get(c.get('parent') or ''), badge)
            pr = sget(st, 'palRole')
            if pr is not None and p['borders'].get(pr.upper()):
                for k, val in BORDER_STYLES[p['borders'][pr.upper()]].items():
                    st = sset(st, k, val)
            c.set('style', st)
