#!/usr/bin/env python3
"""Pure-stdlib deterministic SVG restyle & compose helper (no blind nearest-color snapping)."""
from __future__ import annotations

import argparse, json, os, re, sys
from pathlib import Path
import xml.etree.ElementTree as ET

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from svg_assets import add_symbol, fit_symbol_use, norm_color, resolve_css_var  # noqa: E402

SVG_NS = "http://www.w3.org/2000/svg"
PROTECTED_TOKENS = {
    "scale", "heatmap", "legend", "series", "data", "plot", "trace",
    "warning", "error", "axis", "axes", "curve", "signal", "spectrum", "colorbar",
}


def _tag(el: ET.Element) -> str:
    return el.tag.split("}", 1)[1] if "}" in el.tag else el.tag


def _is_protected(el: ET.Element) -> bool:
    blob = " ".join([el.get("id", ""), el.get("class", ""), el.get("data-role", "")]).lower()
    tokens = set(re.findall(r"[a-z0-9]+", blob))
    return bool(tokens & PROTECTED_TOKENS)


def _best_text_on(bg_hex: str) -> str:
    hx = norm_color(bg_hex) or "#FFFFFF"
    r, g, b = int(hx[1:3], 16) / 255.0, int(hx[3:5], 16) / 255.0, int(hx[5:7], 16) / 255.0
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#0F172A" if lum > 0.45 else "#FFFFFF"


def _match_simple(el: ET.Element, part: str) -> bool:
    part = part.strip()
    if part == "*": return True
    if part.startswith("#"): return el.get("id") == part[1:]
    if part.startswith("."): return part[1:] in el.get("class", "").split()
    return _tag(el) == part


def _match_selector(ancestors: list[ET.Element], sel: str) -> bool:
    if ">" in sel:
        parts = [p.strip() for p in sel.split(">") if p.strip()]
        if len(parts) > len(ancestors): return False
        return all(_match_simple(ancestors[-len(parts) + i], parts[i]) for i in range(len(parts)))
    parts = [p.strip() for p in sel.split() if p.strip()]
    if not parts or not _match_simple(ancestors[-1], parts[-1]): return False
    idx = len(ancestors) - 2
    for part in reversed(parts[:-1]):
        while idx >= 0 and not _match_simple(ancestors[idx], part): idx -= 1
        if idx < 0: return False
        idx -= 1
    return True


def restyle_svg(
    src_path: Path,
    dst_path: Path,
    style_config: dict,
    *,
    color_map: dict[str, str] | None = None,
    preserve_colors: set[str] | list[str] | None = None,
) -> dict:
    """Inline CSS, apply authorized color_map/roles (including <stop>), unify fonts, keep PROTECTED colors."""
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tree = ET.parse(src_path)
    root = tree.getroot()
    rules, var_map = [], {}
    for parent in root.iter():
        for child in list(parent):
            if _tag(child) != "style": continue
            css = re.sub(r"/\*.*?\*/", "", child.text or "", flags=re.S)
            for vn, vv in re.findall(r"(--[\w-]+)\s*:\s*([^;}{]+)", css): var_map[vn.strip()] = vv.strip()
            for sels, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
                for s in sels.split(","):
                    s = s.strip()
                    if s and s != ":root" and "@" not in s:
                        spec = (2 if "#" in s else 0) + (1 if "." in s else 0) + len(s.split())
                        rules.append((spec, s, body.strip()))
            parent.remove(child)
    rules.sort(key=lambda r: r[0])

    cmap = {norm_color(k, var_map): norm_color(v, var_map) for k, v in (color_map or {}).items() if norm_color(k, var_map) and norm_color(v, var_map)}
    keep = {norm_color(c, var_map) for c in (preserve_colors or []) if norm_color(c, var_map)}
    roles_cfg = style_config.get("roles") if isinstance(style_config.get("roles"), dict) else {}
    font_family = ((style_config.get("fonts") or {}).get("family") if isinstance(style_config.get("fonts"), dict) else None) or ""
    remapped_count, protected_skipped, fonts_updated = 0, 0, 0

    def _remap(val: str) -> str:
        nonlocal remapped_count
        hx = norm_color(val, var_map)
        if hx and hx in cmap and hx not in keep:
            remapped_count += 1
            return cmap[hx]
        return resolve_css_var(val, var_map)

    def _walk(el: ET.Element, chain: list[ET.Element], protected: bool) -> None:
        nonlocal protected_skipped, fonts_updated
        cur_chain = chain + [el]
        cur_prot = protected or _is_protected(el)
        matched = [body for _, sel, body in rules if _match_selector(cur_chain, sel)]
        if matched:
            el.set("style", ";".join(matched + ([el.get("style")] if el.get("style") else [])))
        t = _tag(el)
        if font_family and t in ("text", "tspan"):
            el.set("font-family", font_family)
            if el.get("style"):
                el.set("style", re.sub(r"(?i)\bfont-family\s*:[^;]+;?", "", el.get("style")).strip(";"))
            fonts_updated += 1
        if cur_prot:
            protected_skipped += 1
        else:
            role = el.get("data-role")
            if role and role in roles_cfg:
                rv = roles_cfg[role]
                def _apply_role_attr(attr: str, color_hex: str) -> None:
                    el.set(attr, color_hex)
                    if el.get("style"):
                        el.set("style", re.sub(rf"(?i)\b{attr}\s*:[^;]+;?", "", el.get("style")).strip(";"))
                if isinstance(rv, str) and (hx := norm_color(rv)): _apply_role_attr("fill", hx)
                elif isinstance(rv, dict):
                    for a in ("fill", "stroke"):
                        if isinstance(rv.get(a), str) and (hx := norm_color(rv[a])): _apply_role_attr(a, hx)
            if cmap or var_map:
                for attr in ("fill", "stroke", "stop-color", "flood-color"):
                    if el.get(attr): el.set(attr, _remap(el.get(attr)))
                if el.get("style"):
                    el.set("style", re.sub(r"(?i)\b(fill|stroke|stop-color|flood-color)\s*:\s*([^;]+)", lambda m: f"{m[1]}:{_remap(m[2])}", el.get("style")))
        for ch in el: _walk(ch, cur_chain, cur_prot)

    _walk(root, [], False)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(dst_path, encoding="utf-8", xml_declaration=False)
    return {"remapped": remapped_count, "protected_skipped": protected_skipped, "fonts_updated": fonts_updated}


def compose_svg(
    dst_path: Path,
    style_config: dict,
    nodes: list[dict],
    *,
    assets_map: dict[str, Path] | None = None,
    layout: str = "row",
    title: str = "",
) -> dict:
    """Deterministically compose a self-contained editable SVG from style_config + nodes + assets."""
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    canvas = style_config.get("canvas") if isinstance(style_config.get("canvas"), dict) else {}
    w, h = int(canvas.get("width") or 900), int(canvas.get("height") or 420)
    bg = norm_color(canvas.get("background")) or "#FFFFFF"
    pal = style_config.get("palette") if isinstance(style_config.get("palette"), dict) else {}
    panel_fill = norm_color(pal.get("panel") or pal.get("panel_bg")) or "#F8FAFC"
    stroke_col = norm_color(pal.get("stroke") or pal.get("ink")) or "#334155"
    text_col = norm_color(pal.get("text") or pal.get("ink")) or _best_text_on(panel_fill)
    font_fam = ((style_config.get("fonts") or {}).get("family") if isinstance(style_config.get("fonts"), dict) else None) or "Noto Sans CJK SC, Arial, sans-serif"
    stroke_cfg = style_config.get("stroke") if isinstance(style_config.get("stroke"), dict) else {}
    radius = str(stroke_cfg.get("radius", 8))
    conn_w = str(stroke_cfg.get("connector_width", 1.75))

    root = ET.Element(f"{{{SVG_NS}}}svg", viewBox=f"0 0 {w} {h}", width=str(w), height=str(h))
    defs = ET.SubElement(root, f"{{{SVG_NS}}}defs")
    mk = ET.SubElement(defs, f"{{{SVG_NS}}}marker", id="arrow-solid", viewBox="0 0 10 10", refX="8", refY="5", markerWidth="6", markerHeight="6", orient="auto-start-reverse")
    ET.SubElement(mk, f"{{{SVG_NS}}}path", d="M 0 1.5 L 9 5 L 0 8.5 z", fill=stroke_col)
    ET.SubElement(root, f"{{{SVG_NS}}}rect", x="0", y="0", width=str(w), height=str(h), fill=bg)
    top_y = 64 if title else 36
    if title:
        t_el = ET.SubElement(root, f"{{{SVG_NS}}}text", x="36", y="42", fill=text_col, **{"font-family": font_fam, "font-size": "18", "font-weight": "bold"})
        t_el.text = title

    sym_ids, sym_vbs, placed = {}, {}, 0
    amap = assets_map or {}
    for nd in nodes:
        aid = nd.get("asset_id")
        if aid and aid in amap and aid not in sym_ids and Path(amap[aid]).suffix.lower() == ".svg":
            sid = add_symbol(defs, Path(amap[aid]), aid)
            sym_ids[aid] = sid
            sym_el = next((e for e in defs if e.get("id") == sid), None)
            sym_vbs[aid] = sym_el.get("viewBox", "0 0 64 64") if sym_el is not None else "0 0 64 64"

    n = max(1, len(nodes))
    pad_x, gap = 36.0, 28.0
    cols = n if layout == "row" else (1 if layout == "column" else max(1, int((n + 1) // 2)))
    rows_n = (n + cols - 1) // cols
    bw = (w - 2 * pad_x - gap * (cols - 1)) / cols
    bh = (h - top_y - 36.0 - gap * (rows_n - 1)) / rows_n
    centers = []
    for idx, nd in enumerate(nodes):
        r, c = divmod(idx, cols)
        x, y = pad_x + c * (bw + gap), top_y + r * (bh + gap)
        nid = str(nd.get("id") or f"node_{idx + 1}")
        g = ET.SubElement(root, f"{{{SVG_NS}}}g", {"data-node-id": nid})
        ET.SubElement(g, f"{{{SVG_NS}}}rect", x=f"{x:.1f}", y=f"{y:.1f}", width=f"{bw:.1f}", height=f"{bh:.1f}", rx=radius, fill=panel_fill, stroke=stroke_col, **{"stroke-width": "1.5"})
        aid = nd.get("asset_id")
        icon_h = bh * 0.52 if aid else 0.0
        if aid and aid in sym_ids:
            fit_symbol_use(g, sym_ids[aid], aid, x + 8, y + 8, bw - 16, icon_h, sym_vbs[aid], gap=4.0)
            placed += 1
        elif aid and aid in amap:
            try: href_rel = os.path.relpath(Path(amap[aid]).resolve(), dst_path.parent.resolve()).replace("\\", "/")
            except ValueError: href_rel = str(amap[aid])
            ET.SubElement(g, f"{{{SVG_NS}}}image", {"href": href_rel, "data-asset-id": str(aid), "x": f"{x + 12:.1f}", "y": f"{y + 10:.1f}", "width": f"{bw - 24:.1f}", "height": f"{icon_h:.1f}"})
            placed += 1
        lbl = str(nd.get("label") or nid)
        ty = y + icon_h + 26 if aid else y + bh * 0.52
        tx = ET.SubElement(g, f"{{{SVG_NS}}}text", x=f"{x + bw/2:.1f}", y=f"{ty:.1f}", fill=text_col, **{"text-anchor": "middle", "font-family": font_fam, "font-size": "13"})
        tx.text = lbl
        if val := nd.get("value"):
            tv = ET.SubElement(g, f"{{{SVG_NS}}}text", x=f"{x + bw/2:.1f}", y=f"{ty + 20:.1f}", fill=text_col, **{"text-anchor": "middle", "font-family": font_fam, "font-size": "12"})
            tv.text = str(val)
        centers.append((x, y, bw, bh, nid))
    for i in range(len(centers) - 1):
        ax, ay, aw, ah, anid = centers[i]
        bx, by, bw2, bh2, bnid = centers[i + 1]
        if abs(ay - by) < 1.0:
            x1, y1, x2, y2 = ax + aw + 4, ay + ah / 2, bx - 6, by + bh2 / 2
        else:
            x1, y1, x2, y2 = ax + aw / 2, ay + ah + 4, bx + bw2 / 2, by - 6
        ET.SubElement(root, f"{{{SVG_NS}}}line", x1=f"{x1:.1f}", y1=f"{y1:.1f}", x2=f"{x2:.1f}", y2=f"{y2:.1f}", stroke=stroke_col, **{"stroke-width": conn_w, "marker-end": "url(#arrow-solid)", "data-from": anid, "data-to": bnid})
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(dst_path, encoding="utf-8", xml_declaration=False)
    return {"nodes": len(nodes), "assets_placed": placed, "output": str(dst_path)}


def main() -> int:
    ap = argparse.ArgumentParser(prog="style_apply.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_re = sub.add_parser("restyle")
    p_re.add_argument("--src", required=True); p_re.add_argument("--dst", required=True); p_re.add_argument("--style", required=True)
    p_re.add_argument("--color-map"); p_re.add_argument("--preserve-colors")
    p_co = sub.add_parser("compose")
    p_co.add_argument("--dst", required=True); p_co.add_argument("--style", required=True); p_co.add_argument("--spec", required=True)
    ns = ap.parse_args()
    cfg = json.loads(Path(ns.style).read_text(encoding="utf-8-sig"))
    if ns.cmd == "restyle":
        cm = json.loads(ns.color_map) if ns.color_map else None
        pc = json.loads(ns.preserve_colors) if ns.preserve_colors else None
        res = restyle_svg(Path(ns.src), Path(ns.dst), cfg, color_map=cm, preserve_colors=pc)
    else:
        spec = json.loads(Path(ns.spec).read_text(encoding="utf-8-sig"))
        amap = {k: Path(v) for k, v in (spec.get("assets") or {}).items()}
        res = compose_svg(Path(ns.dst), cfg, spec.get("nodes") or [], assets_map=amap, layout=spec.get("layout", "row"), title=spec.get("title", ""))
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
