#!/usr/bin/env python3
"""Pure-stdlib media probe, SVG/CSS inspector, asset inliner, and renderer helper."""
from __future__ import annotations

from svg_assets import inline_svg_assets, instances
import hashlib, importlib.util, math, os, re, shutil, struct, subprocess, sys, unicodedata, zlib
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
SAFE_CJK_FAMILIES = ("noto sans cjk", "source han sans", "wenquanyi", "microsoft yahei", "simhei", "pingfang")
CSS_NAMED_COLORS = {
    "white": "#FFFFFF", "black": "#000000", "red": "#FF0000", "green": "#008000", "blue": "#0000FF",
    "gray": "#808080", "grey": "#808080", "yellow": "#FFFF00", "orange": "#FFA500", "purple": "#800080",
    "cyan": "#00FFFF", "navy": "#000080", "teal": "#008080", "silver": "#C0C0C0", "maroon": "#800000",
    "olive": "#808000", "lime": "#00FF00", "aqua": "#00FFFF", "fuchsia": "#FF00FF", "magenta": "#FF00FF",
    "indigo": "#4B0082", "slate": "#708090", "lightgray": "#D3D3D3", "lightgrey": "#D3D3D3",
    "darkgray": "#A9A9A9", "darkgrey": "#A9A9A9",
}


def strip_ns(tag: str) -> str: return tag.split("}", 1)[1] if "}" in tag else tag
def get_href(elem: ET.Element) -> str | None: return elem.attrib.get("href") or elem.attrib.get(XLINK_HREF)
def safe_name(raw: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(raw or "")).strip("_")
    return cleaned or f"item_{hashlib.md5(str(raw).encode('utf-8')).hexdigest()[:8]}"
def norm_text(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "").replace("\u00b5", "\u03bc")
    for d in ("\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2015", "\u2212"): s = s.replace(d, "-")
    return re.sub(r"\s+", "", s)
def norm_hex(color: str | None) -> str | None:
    if not isinstance(color, str) or not color: return None
    c = color.strip().lower()
    if not c or c in ("none", "transparent", "currentcolor", "inherit", "initial", "unset") or c.startswith("url("): return None
    if c in CSS_NAMED_COLORS: return CSS_NAMED_COLORS[c]
    if c.startswith("#"):
        h = c[1:]
        if len(h) in (3, 4) and all(ch in "0123456789abcdef" for ch in h):
            return None if (len(h) == 4 and h[3] == "0") else "#" + "".join(ch * 2 for ch in h[:3]).upper()
        if len(h) in (6, 8) and all(ch in "0123456789abcdef" for ch in h):
            return None if (len(h) == 8 and h[6:8] == "00") else "#" + h[:6].upper()
        return None
    if m := re.match(r"rgba?\(\s*([^)]+)\s*\)", c):
        parts = [p.strip() for p in m.group(1).split(",")]
        if len(parts) >= 3:
            if len(parts) == 4:
                try:
                    if float(parts[3]) <= 0: return None
                except ValueError: pass
            try:
                rgb = [max(0, min(255, round(float(p[:-1]) * 2.55) if p.endswith("%") else round(float(p)))) for p in parts[:3]]
                return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"
            except ValueError: return None
    return None
def parse_inline_style(style_str: str) -> dict[str, str]:
    return {k.strip().lower(): v.strip() for item in (style_str or "").split(";") if ":" in item for k, v in [item.split(":", 1)]}
def read_png_dimensions(path: Path) -> tuple[int, int] | None:
    try: data = path.read_bytes()
    except OSError: return None
    if len(data) < 33 or data[:8] != PNG_MAGIC or data[12:16] != b"IHDR" or struct.unpack(">I", data[8:12])[0] < 13: return None
    w, h = struct.unpack(">II", data[16:24])
    return (w, h) if w > 0 and h > 0 else None
def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c; pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)


def _decode_png_stdlib(data: bytes) -> dict:
    if len(data) < 33 or data[:8] != PNG_MAGIC:
        return {"probe_status": "skipped", "reason": "not a valid PNG file"}
    pos, plte, trns, idat = 8, [], b"", []
    w = h = bd = ct = il = 0
    while pos + 8 <= len(data):
        ln, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if ctype == b"IHDR" and len(chunk) >= 13: w, h, bd, ct, _, _, il = struct.unpack(">IIBBBBB", chunk[:13])
        elif ctype == b"PLTE": plte = [(chunk[i], chunk[i + 1], chunk[i + 2]) for i in range(0, len(chunk) - 2, 3)]
        elif ctype == b"tRNS": trns = chunk
        elif ctype == b"IDAT": idat.append(chunk)
        elif ctype == b"IEND": break
    if w <= 0 or h <= 0: return {"probe_status": "skipped", "reason": "invalid PNG dimensions"}
    if interlace_err := (il != 0 or bd != 8 or ct not in (0, 2, 3, 4, 6)):
        return {"probe_status": "skipped", "width": w, "height": h, "aspect_ratio": round(w / h, 3),
                "reason": f"unsupported PNG mode (bit_depth={bd}, color_type={ct}, interlace={il})"}
    try: raw = zlib.decompress(b"".join(idat))
    except zlib.error as exc: return {"probe_status": "skipped", "width": w, "height": h, "reason": f"zlib error: {exc}"}
    bpp = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ct]; stride = w * bpp
    if len(raw) < h * (stride + 1): return {"probe_status": "skipped", "width": w, "height": h, "reason": "truncated IDAT"}
    rows, prev, idx = [], bytes(stride), 0
    for _ in range(h):
        ft, ln = raw[idx], bytearray(raw[idx + 1:idx + 1 + stride]); idx += 1 + stride
        if ft == 1:
            for x in range(bpp, stride): ln[x] = (ln[x] + ln[x - bpp]) & 0xFF
        elif ft == 2:
            for x in range(stride): ln[x] = (ln[x] + prev[x]) & 0xFF
        elif ft == 3:
            for x in range(stride): ln[x] = (ln[x] + (((ln[x - bpp] if x >= bpp else 0) + prev[x]) >> 1)) & 0xFF
        elif ft == 4:
            for x in range(stride): ln[x] = (ln[x] + _paeth(ln[x - bpp] if x >= bpp else 0, prev[x], prev[x - bpp] if x >= bpp else 0)) & 0xFF
        prev = bytes(ln); rows.append(prev)
    tg = trns[1] if (ct == 0 and len(trns) >= 2) else None
    trgb = (trns[1], trns[3], trns[5]) if (ct == 2 and len(trns) >= 6) else None
    def get_rgba(x: int, y: int) -> tuple[int, int, int, int]:
        row, o = rows[y], x * bpp
        if ct == 0: v = row[o]; return (v, v, v, 0 if tg == v else 255)
        if ct == 2: rgb = (row[o], row[o + 1], row[o + 2]); return (*rgb, 0 if trgb == rgb else 255)
        if ct == 3: pi = row[o]; return (*(plte[pi] if pi < len(plte) else (0, 0, 0)), trns[pi] if pi < len(trns) else 255)
        if ct == 4: return (row[o], row[o], row[o], row[o + 1])
        return (row[o], row[o + 1], row[o + 2], row[o + 3])
    return _summarize_pixels(w, h, get_rgba)


def _summarize_pixels(w: int, h: int, get_rgba) -> dict:
    step = max(1, int(math.sqrt((w * h) / 4000)))
    while (math.ceil(w / step) * math.ceil(h / step)) > 4000:
        step += 1
    border: Counter[tuple[int, int, int]] = Counter()
    for x in range(0, w, step):
        for y in (0, h - 1):
            r, g, b, a = get_rgba(x, y)
            if a >= 128: border[(r, g, b)] += 1
    for y in range(0, h, step):
        for x in (0, w - 1):
            r, g, b, a = get_rgba(x, y)
            if a >= 128: border[(r, g, b)] += 1
    bg = border.most_common(1)[0][0] if border else (255, 255, 255)
    buckets, rh, ch, sampled, non_bg = {}, Counter(), Counter(), 0, 0
    for y in range(0, h, step):
        for x in range(0, w, step):
            r, g, b, a = get_rgba(x, y)
            if a < 128: continue
            sampled += 1
            if abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2]) > 36: non_bg += 1; rh[y] += 1; ch[x] += 1
            if (r > 240 and g > 240 and b > 240) or (r < 20 and g < 20 and b < 20): continue
            acc = buckets.setdefault((r >> 4, g >> 4, b >> 4), [0, 0, 0, 0, w, h, 0, 0])
            acc[0] += r; acc[1] += g; acc[2] += b; acc[3] += 1
            acc[4], acc[5] = min(acc[4], x), min(acc[5], y)
            acc[6], acc[7] = max(acc[6], x), max(acc[7], y)
    top = sorted(buckets.values(), key=lambda v: v[3], reverse=True)[:8]
    palette = [f"#{v[0] // v[3]:02X}{v[1] // v[3]:02X}{v[2] // v[3]:02X}" for v in top]
    # Bounding boxes cover all samples of a bucket, including disconnected patches.
    samples = math.ceil(w / step) * math.ceil(h / step)
    regions = [
        {"hex": color, "area_fraction": round(v[3] / samples, 4),
         "bounds": [round(v[4]/w, 3), round(v[5]/h, 3),
                    round(min(w, v[6]+step)/w, 3), round(min(h, v[7]+step)/h, 3)]}
        for color, v in zip(palette, top)
    ]
    non_bg_ratio = round(non_bg / max(1, sampled), 4)
    bg_is_blank = (bg[0] > 240 and bg[1] > 240 and bg[2] > 240) or (bg[0] < 20 and bg[1] < 20 and bg[2] < 20)
    blank_or_corrupt = bool(sampled == 0 or (bg_is_blank and non_bg_ratio < 0.005))
    hint = "horizontal_flow" if w >= h * 1.25 else ("vertical_flow" if h >= w * 1.2 else "balanced_grid")
    return {"probe_status": "ok", "width": w, "height": h, "aspect_ratio": round(w / h, 3),
            "background_hex": f"#{bg[0]:02X}{bg[1]:02X}{bg[2]:02X}", "palette_hex_top": palette,
            "color_regions": regions, "layout_hint": hint, "active_row_bands": len(rh), "active_col_bands": len(ch),
            "non_bg_ratio": non_bg_ratio, "color_bucket_count": len(buckets), "blank_or_corrupt": blank_or_corrupt}

def probe_png(path: Path) -> dict:
    if not path.exists() or path.stat().st_size == 0:
        return {"probe_status": "skipped", "reason": "file missing or empty"}
    if importlib.util.find_spec("PIL") is not None:
        try:
            from PIL import Image  # type: ignore
            with Image.open(path) as img:
                rgba = img.convert("RGBA"); px = rgba.load()
                res = _summarize_pixels(*rgba.size, lambda x, y: px[x, y])
                res["decoder"] = "PIL"; return res
        except Exception: pass
    if path.suffix.lower() != ".png":
        return {"probe_status": "skipped", "reason": f"non-PNG image without PIL ({path.suffix})"}
    res = _decode_png_stdlib(path.read_bytes()); res["decoder"] = "stdlib"; return res

def _parse_num_unit(val: str | None) -> float | None:
    m = re.match(r"^\s*([+-]?\d+(?:\.\d+)?)\s*(px|pt|mm|cm|in)?\s*$", val or "", re.I)
    return float(m.group(1)) if m and float(m.group(1)) > 0 else None
def probe_svg(path: Path) -> dict:
    info: dict = {"valid": False, "error": None, "all_ids": [], "duplicate_ids": [], "dangling_refs": [],
                  "risky_classes": [], "duplicate_css_classes": [], "host_colors": [], "all_colors": [],
                  "effective_colors": [], "text_list": [], "fonts": [], "host_fonts": [], "font_sizes": [],
                  "stroke_widths": [], "marker_ids": [], "background_hex": None, "namespace_collision_risk": False,
                  "geometry_issues": [], "image_refs": [], "asset_id_counts": {}, "node_id_counts": {}, "has_cjk_text": False}
    try: root = ET.fromstring(path.read_text(encoding="utf-8-sig"))
    except Exception as exc: info["error"] = str(exc); return info

    root_tag, vb = strip_ns(root.tag), root.attrib.get("viewBox")
    w, h = _parse_num_unit(root.attrib.get("width")), _parse_num_unit(root.attrib.get("height"))
    vb_ok, vb_box = False, (0.0, 0.0, w or 0.0, h or 0.0)
    if vb and len(re.split(r"[\s,]+", vb.strip())) == 4:
        try:
            parts = [float(p) for p in re.split(r"[\s,]+", vb.strip())]
            if parts[2] > 0 and parts[3] > 0: vb_ok, vb_box = True, (parts[0], parts[1], parts[2], parts[3])
        except ValueError: vb_ok = False
    info.update({"root_tag": root_tag, "viewBox": vb, "width": root.attrib.get("width"),
                 "height": root.attrib.get("height"), "has_valid_canvas": vb_ok or (w is not None and h is not None)})
    info["valid"] = root_tag == "svg" and info["has_valid_canvas"]

    all_ids, id_set, dup_ids, refs, css_blocks = [], set(), set(), [], []
    for elem in root.iter():
        if "id" in elem.attrib:
            eid = elem.attrib["id"]
            if not eid.strip(): dup_ids.add("<empty-id>")
            else:
                if eid in id_set: dup_ids.add(eid)
                id_set.add(eid); all_ids.append(eid)
        if strip_ns(elem.tag) == "style" and elem.text: css_blocks.append(elem.text)
        href = get_href(elem)
        if href and href.startswith("#") and strip_ns(elem.tag) == "use": refs.append(href[1:])
        for aval in elem.attrib.values(): refs.extend(re.findall(r"url\(\s*#([^)\s]+)\s*\)", aval))
    css_text = "\n".join(css_blocks)
    refs.extend(re.findall(r"url\(\s*#([^)\s]+)\s*\)", css_text))
    risky_cls = sorted(set(re.findall(r"\.(?:cls-\d+|st\d+)\b", css_text)))
    dup_cls = sorted(k for k, cnt in Counter(re.findall(r"\.([A-Za-z0-9_-]+)\s*(?:,|\{)", css_text)).items() if cnt > 1)
    host_colors, all_colors, effective_colors, css_fonts, style_blocks = [], [], [], [], []
    fonts, host_fonts, image_refs, marker_ids, arrows = [], [], [], [], []
    font_sizes, stroke_widths, text_boxes, geom_issues = set(), set(), [], []
    bg_hex = norm_hex(parse_inline_style(root.attrib.get("style", "")).get("background-color") or parse_inline_style(root.attrib.get("style", "")).get("background") or root.attrib.get("fill"))
    active = instances(root, css_text, info)
    info["has_cjk_text"] = any(CJK_RE.search(s) for s in info["text_list"])
    used_ref_set = set(refs)
    act_cls, act_ids, act_tags, host_cls, host_ids, host_tags = set(), set(), set(), set(), set(), set()
    def _fnum(v: str | None) -> float | None:
        try: return float(re.sub(r"(?:px|pt)$", "", (v or "").strip(), flags=re.I)) if v else None
        except ValueError: return None
    def _tr_delta(tr: str | None) -> tuple[float, float] | None:
        if not tr: return (0.0, 0.0)
        if re.search(r"\b(?:rotate|scale|skew|matrix)\b", tr, re.I): return None
        m = re.findall(r"translate\(\s*([+-]?\d+(?:\.\d+)?)(?:[\s,]+([+-]?\d+(?:\.\d+)?))?\s*\)", tr, re.I)
        return (sum(float(a) for a, _ in m), sum(float(b or 0) for _, b in m)) if m else (0.0, 0.0)
    def walk(el: ET.Element, in_defs: bool, defs_active: bool, tx: float, ty: float, geom_ok: bool) -> None:
        nonlocal bg_hex
        tag = strip_ns(el.tag)
        cur_defs = in_defs or tag in ("defs", "symbol", "marker")
        cur_active = defs_active or (tag in ("marker", "pattern") and el.get("id") in used_ref_set)
        if tag == "marker" and (mid := el.attrib.get("id")): marker_ids.append(mid)
        if tag == "style" and el.text: style_blocks.append((cur_defs, el.text))
        if el in active or cur_active:
            act_tags.add(tag); act_cls.update(el.attrib.get("class", "").split())
            if eid := el.attrib.get("id"): act_ids.add(eid)
        if not cur_defs and el in active:
            host_tags.add(tag); host_cls.update(el.attrib.get("class", "").split())
            if eid := el.attrib.get("id"): host_ids.add(eid)
        st = parse_inline_style(el.attrib.get("style", ""))
        ff = el.attrib.get("font-family") or st.get("font-family")
        if ff:
            fonts.append(ff.strip())
            if not cur_defs and tag in ("text", "tspan"): host_fonts.append(ff.strip())
        if (fs := _fnum(el.attrib.get("font-size") or st.get("font-size"))) and not cur_defs and tag in ("text", "tspan"):
            font_sizes.add(round(fs, 2))
        if (sw := _fnum(el.attrib.get("stroke-width") or st.get("stroke-width"))) and not cur_defs:
            stroke_widths.add(round(sw, 2))
        td = _tr_delta(el.attrib.get("transform")) if geom_ok else None
        cur_ok, cx, cy = (td is not None), tx + (td[0] if td else 0.0), ty + (td[1] if td else 0.0)
        if (cur_ok and not cur_defs and el in active and el.get("data-from") and el.get("data-to")
                and (el.get("marker-end") or st.get("marker-end")) and not (el.get("marker-start") or st.get("marker-start"))):
            d = el.get("d", "").strip()
            if tag == "line":
                pts = [_fnum(el.get(k, "0")) for k in ("x1", "y1", "x2", "y2")]
            elif tag == "path" and re.fullmatch(r"M[-+.\d,\s]+L[-+.\d,\s]+", d):
                pts = [_fnum(s) for s in re.split(r"[\s,L]+", d[1:].strip())]
            else:
                pts = []
            if len(pts) == 4 and None not in pts:
                arrows.append((el.get("data-from"), el.get("data-to"), pts[2]-pts[0], pts[3]-pts[1]))
        if not cur_defs and tag == "rect" and cur_ok and vb_box[2] > 0 and vb_box[3] > 0:
            rx, ry, rw, rh = _fnum(el.attrib.get("x")) or 0.0, _fnum(el.attrib.get("y")) or 0.0, _fnum(el.attrib.get("width")) or 0.0, _fnum(el.attrib.get("height")) or 0.0
            if not bg_hex and rw >= vb_box[2] * 0.8 and rh >= vb_box[3] * 0.8:
                bg_hex = norm_hex(el.attrib.get("fill") or st.get("fill"))
            if rw > 0 and rh > 0 and (cx + rx < vb_box[0] - 10 or cy + ry < vb_box[1] - 10 or cx + rx + rw > vb_box[0] + vb_box[2] + 10 or cy + ry + rh > vb_box[1] + vb_box[3] + 10):
                geom_issues.append(f"rect out of viewBox at ({cx+rx:.0f},{cy+ry:.0f},{rw:.0f}x{rh:.0f})")
        if tag == "text" and el in active:
            txt = "".join(el.itertext()).strip()
            if txt:
                if not cur_defs and tag == "text" and cur_ok and vb_box[2] > 0 and vb_box[3] > 0:
                    lines = ["".join(sp.itertext()).strip() for sp in el if strip_ns(sp.tag) == "tspan" and (sp.get("x") or sp.get("dy"))]
                    lines = [ln for ln in lines if ln] or [txt]
                    tfs = fs or 12.0
                    est_w = max(sum(tfs * (0.95 if ord(ch) > 127 else 0.58) for ch in ln) for ln in lines if ln)
                    px, py = cx + (_fnum(el.attrib.get("x")) or 0.0), cy + (_fnum(el.attrib.get("y")) or 0.0)
                    anc = (el.attrib.get("text-anchor") or st.get("text-anchor") or "start").lower()
                    x0 = px - est_w / 2 if anc == "middle" else (px - est_w if anc == "end" else px)
                    x1, y0, y1 = x0 + est_w, py - 0.85 * tfs, py + 0.25 * tfs * max(1, len(lines))
                    if x0 < vb_box[0] - 10 or y0 < vb_box[1] - 10 or x1 > vb_box[0] + vb_box[2] + 10 or y1 > vb_box[1] + vb_box[3] + 10:
                        geom_issues.append(f"text out of viewBox ({x0:.0f},{y0:.0f}..{x1:.0f},{y1:.0f}): {txt[:20]}")
                    text_boxes.append((x0, y0, x1, y1, txt[:20]))
        if tag == "image" and el in active and get_href(el): image_refs.append(get_href(el))
        for cname in ("fill", "stroke", "stop-color"):
            hx = norm_hex(el.attrib.get(cname) or st.get(cname))
            if hx:
                all_colors.append(hx)
                if tag != "stop" and (el in active or cur_active): effective_colors.append(hx)
                if not cur_defs and el in active and tag not in ("stop", "image"): host_colors.append(hx)
        for child in el: walk(child, cur_defs, cur_active, cx, cy, cur_ok)
    walk(root, False, False, 0.0, 0.0, True)
    for i in range(len(text_boxes)):
        ax0, ay0, ax1, ay1, at = text_boxes[i]
        for bx0, by0, bx1, by1, bt in text_boxes[i + 1:]:
            iw, ih = min(ax1, bx1) - max(ax0, bx0), min(ay1, by1) - max(ay0, by0)
            if iw > 8 and ih > 5 and (iw * ih) > 0.35 * min((ax1 - ax0) * (ay1 - ay0), (bx1 - bx0) * (by1 - by0)):
                geom_issues.append(f"text overlap ({at!r} vs {bt!r}) near ({max(ax0,bx0):.0f},{max(ay0,by0):.0f})")
    def _hits(sel: str, cs: set[str], ids: set[str], ts: set[str]) -> bool:
        for p in sel.split(","):
            sc, si = set(re.findall(r"\.([A-Za-z0-9_-]+)", p)), set(re.findall(r"#([A-Za-z0-9_-]+)", p))
            if (sc <= cs and si <= ids) if (sc or si) else ("*" in p or bool(set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_-]*\b", p)) & ts)): return True
        return False
    for in_defs_st, raw_css in style_blocks:
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", raw_css, flags=re.DOTALL)):
            use_eff = _hits(sel, act_cls, act_ids, act_tags)
            use_host = _hits(sel, host_cls, host_ids, host_tags)
            for prop, val in re.findall(r"([a-zA-Z-]+)\s*:\s*([^;}{]+)", body):
                p = prop.strip().lower()
                if p in ("fill", "stroke", "stop-color") and (hx := norm_hex(val)):
                    all_colors.append(hx)
                    if use_eff: effective_colors.append(hx)
                    if use_host: host_colors.append(hx)
                elif p == "font-family" and use_eff: css_fonts.append(val.strip())
    ns_risk = bool(risky_cls or dup_cls or not vb_ok or any(re.fullmatch(r"(?:[a-z]|cls-\d+|st\d+|clip\d+|grad\d+|mask\d+|path\d+)", i, re.I) for i in all_ids))
    info.update({"id_count": len(all_ids), "all_ids": all_ids, "ids_preview": all_ids[:15],
                 "duplicate_ids": sorted(dup_ids), "dangling_refs": sorted(set(r for r in refs if r not in id_set)),
                 "risky_classes": risky_cls, "duplicate_css_classes": dup_cls, "host_colors": sorted(set(host_colors)),
                 "all_colors": sorted(set(all_colors)), "effective_colors": sorted(set(effective_colors)),
                 "fonts": list(dict.fromkeys(css_fonts + fonts)), "host_fonts": list(dict.fromkeys(host_fonts)),
                 "font_sizes": sorted(font_sizes), "stroke_widths": sorted(stroke_widths), "marker_ids": list(dict.fromkeys(marker_ids)),
                 "background_hex": bg_hex, "namespace_collision_risk": ns_risk, "geometry_issues": geom_issues[:8],
                  "image_refs": image_refs, "arrows": arrows})
    return info


def probe_env(resources_yaml_text: str = "") -> dict:
    libs = {k: (importlib.util.find_spec(k) is not None) for k in ("PIL", "matplotlib", "cairosvg", "svgwrite", "lxml")}
    renderers = ["cairosvg"] if libs["cairosvg"] else []
    renderers.extend(t for t in ("rsvg-convert", "inkscape", "resvg", "chromium", "google-chrome") if shutil.which(t))
    cjk_fonts: list[str] = []
    if shutil.which("fc-list"):
        try:
            out = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=5).stdout.lower()
            for fam in ("Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Micro Hei",
                        "Microsoft YaHei", "SimHei", "DejaVu Sans", "Arial", "Liberation Sans"):
                if fam.lower() in out: cjk_fonts.append(fam)
        except Exception: pass
    rec = ", ".join(dict.fromkeys(cjk_fonts + ["Noto Sans CJK SC", "Arial", "Liberation Sans", "DejaVu Sans", "sans-serif"]))
    gen_tools = [exe for exe in ("image-gen", "flux-cli", "dalle-cli") if shutil.which(exe)]
    for line in (resources_yaml_text or "").splitlines():
        m = re.match(r"^\s*[-*]?\s*(?:name|tool|image_gen|generator|model|service|endpoint|command|provider|api)\s*:\s*([^\s#]+)", line, re.I)
        if m and m.group(1).strip("'\"").lower() not in ("none", "null", "false", "harness", "deepseek", "official-deepseek-harness", "data", "tool"):
            gen_tools.append(m.group(1).strip("'\""))
    env_pat = re.compile(r"^(?:IMAGE|FLUX|DALLE|OPENAI|GEMINI|NANO|BANANA|DASHSCOPE|STABILITY|REPLICATE|MIDJOURNEY|WANX|IDEOGRAM).*?(?:KEY|TOKEN|URL|ENDPOINT|MODEL)$", re.I)
    image_env_keys = sorted(k for k, v in os.environ.items() if v and env_pat.match(k))
    return {"renderers": renderers, "best_renderer": renderers[0] if renderers else None,
            "has_pil": libs["PIL"], "python_libs": libs, "cjk_fonts": cjk_fonts,
            "recommended_font_family": rec, "image_gen_tools": sorted(set(gen_tools)),
            "image_env_keys": image_env_keys, "resources_yaml_excerpt": (resources_yaml_text or "").strip()[:1500]}


def render_svg_to_png(svg_path: Path, png_path: Path, renderer: str | None) -> tuple[bool, str]:
    if not renderer: return False, "no renderer available"
    try:
        png_path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=png_path.parent) as tmp:
            preview = Path(tmp)/"preview.png"
            ok, message = _export(svg_path, preview, renderer)
            if not ok:
                return False, message
            data = probe_png(preview)
            if data.get("blank_or_corrupt") or (data["probe_status"] != "ok" and
                    not data.get("reason","").startswith("unsupported PNG mode")):
                return False, "invalid or blank render, previous preview preserved"
            preview.replace(png_path)
            return True, message
    except OSError as exc:
        return False, f"cannot save render: {exc}"


def _export(svg_path, png_path, renderer):
    cwd, svg_name, png_abs = str(svg_path.parent.resolve()), svg_path.name, str(png_path.resolve())
    cmds = {"cairosvg": [sys.executable, "-B", "-c", f"import cairosvg; cairosvg.svg2png(url={svg_name!r}, write_to={png_abs!r})"],
            "rsvg-convert": ["rsvg-convert", svg_name, "-o", png_abs], "inkscape": ["inkscape", svg_name, "--export-type=png", f"--export-filename={png_abs}"],
            "resvg": ["resvg", svg_name, png_abs], "chromium": ["chromium", "--headless", "--disable-gpu", f"--screenshot={png_abs}", svg_name],
            "google-chrome": ["google-chrome", "--headless", "--disable-gpu", f"--screenshot={png_abs}", svg_name]}
    if renderer not in cmds: return False, f"unsupported renderer: {renderer}"
    try:
        proc = subprocess.run(cmds[renderer], cwd=cwd, capture_output=True, text=True, timeout=30)
        return (True, f"rendered via {renderer}") if (proc.returncode == 0 and read_png_dimensions(png_path)) else (False, f"{renderer} failed (rc={proc.returncode}): {proc.stderr.strip()[:200]}")
    except Exception as exc: return False, f"{renderer} exception: {exc}"
