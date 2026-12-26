"""Small standard-library helpers for self-contained, editable SVG assets."""
from __future__ import annotations

import base64, colorsys, hashlib, re, shutil
from collections import Counter, defaultdict
from pathlib import Path
import xml.etree.ElementTree as ET

_NAMED_HEX = {
    "white": "#FFFFFF", "black": "#000000", "red": "#FF0000", "green": "#008000", "blue": "#0000FF",
    "gray": "#808080", "grey": "#808080", "yellow": "#FFFF00", "orange": "#FFA500", "purple": "#800080",
    "cyan": "#00FFFF", "navy": "#000080", "teal": "#008080", "silver": "#C0C0C0", "maroon": "#800000",
    "olive": "#808000", "lime": "#00FF00", "aqua": "#00FFFF", "fuchsia": "#FF00FF", "magenta": "#FF00FF",
    "indigo": "#4B0082", "slate": "#708090", "lightgray": "#D3D3D3", "lightgrey": "#D3D3D3",
}


def resolve_css_var(val: str, var_map: dict[str, str] | None = None) -> str:
    if not val or "var(" not in val: return val
    vm = var_map or {}
    def _sub(m: re.Match) -> str:
        name, fb = m.group(1).strip(), (m.group(2) or "").strip()
        return vm.get(name, fb or m.group(0))
    return re.sub(r"var\(\s*(--[\w-]+)\s*(?:,\s*([^)]+))?\)", _sub, val)


def norm_color(color: str | None, var_map: dict[str, str] | None = None) -> str | None:
    if not color: return None
    c = resolve_css_var(color, var_map).strip().lower()
    if not c or c in ("none", "transparent", "currentcolor", "inherit", "initial", "unset") or c.startswith("url("): return None
    if c in _NAMED_HEX: return _NAMED_HEX[c]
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
            try:
                if len(parts) == 4 and float(parts[3]) <= 0: return None
                rgb = [max(0, min(255, round(float(p[:-1]) * 2.55) if p.endswith("%") else round(float(p)))) for p in parts[:3]]
                return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"
            except ValueError: return None
    if m := re.match(r"hsla?\(\s*([^)]+)\s*\)", c):
        parts = [p.strip() for p in m.group(1).split(",")]
        if len(parts) >= 3:
            try:
                if len(parts) == 4 and float(parts[3]) <= 0: return None
                h_deg = float(re.sub(r"deg$", "", parts[0])) % 360.0
                s_pct = float(parts[1].rstrip("%")) / 100.0
                l_pct = float(parts[2].rstrip("%")) / 100.0
                r, g, b = colorsys.hls_to_rgb(h_deg / 360.0, max(0.0, min(1.0, l_pct)), max(0.0, min(1.0, s_pct)))
                return f"#{round(r*255):02X}{round(g*255):02X}{round(b*255):02X}"
            except ValueError: return None
    return None


def asset_prefix(aid: str) -> str:
    """Keep generated XML IDs and CSS selectors stable across additions."""
    stem = re.sub("[^a-zA-Z0-9_-]+", "_", aid).strip("_")[:36]
    return "a_" + stem + "_" + hashlib.sha256(aid.encode()).hexdigest()[:10]


def fit_symbol_use(parent: ET.Element, symbol_id: str, aid: str, x: float, y: float, w: float, h: float, src_viewbox: str = "0 0 100 100", gap: float = 4.0) -> ET.Element:
    """Place a <use> with aspect-preserving xMidYMid meet centering inside (x,y,w,h)."""
    dims = [float(v) for v in re.split(r"[\s,]+", src_viewbox.strip())]
    vw, vh = (dims[2], dims[3]) if len(dims) == 4 and dims[2] > 0 and dims[3] > 0 else (w, h)
    iw, ih = max(1.0, w - 2.0 * gap), max(1.0, h - 2.0 * gap)
    scale = min(iw / vw, ih / vh)
    dw, dh = vw * scale, vh * scale
    dx, dy = x + (w - dw) / 2.0, y + (h - dh) / 2.0
    ns = parent.tag[:parent.tag.find("}") + 1] if "}" in parent.tag else ""
    return ET.SubElement(parent, ns + "use", {"href": f"#{symbol_id}", "data-asset-id": str(aid), "x": f"{dx:.2f}", "y": f"{dy:.2f}", "width": f"{dw:.2f}", "height": f"{dh:.2f}"})


def add_symbol(defs, path, aid, symbol_id=None, color_map=None, preserve_colors=None):
    """Import one standalone SVG into an ElementTree defs. Return its local ID."""
    root = ET.parse(path).getroot()
    tag = lambda e: e.tag.split("}")[-1]
    sid = symbol_id or asset_prefix(str(aid))
    if tag(root) != "svg" or not re.fullmatch(r"[\w-]+", sid):
        raise ValueError(f"{aid}: expected svg and a simple symbol ID")
    vb = root.get("viewBox")
    if not vb:
        def pixels(key):
            m = re.fullmatch(r"\s*(\d*\.?\d+)\s*(px|in|pt|mm|cm)?\s*", root.get(key, ""))
            if not m:
                raise ValueError(f"{aid}: missing viewBox or absolute size")
            return float(m[1])*{None:1,"px":1,"in":96,"pt":96/72,"mm":96/25.4,"cm":96/2.54}[m[2]]
        vb = f"0 0 {pixels('width'):g} {pixels('height'):g}"
    dims = [float(v) for v in re.split(r"[\s,]+", vb.strip())]
    if len(dims) != 4 or min(dims[2:]) <= 0:
        raise ValueError(f"{aid}: invalid viewBox")
    old = [e.get("id") for e in root.iter() if e.get("id")]
    ids = {k: f"{sid}_{k}" for k in old}
    if len(old) != len(ids) or ({sid, *ids.values()} & {e.get("id") for e in defs.iter()}):
        raise ValueError(f"{aid}: duplicate ID, import each asset once per figure")
    def local(key):
        if key not in ids:
            raise ValueError(f"{aid}: unresolved #{key}")
        return ids[key]
    def urls(value):
        return re.sub(r"""url\(\s*['"]?#([^'")\s]+)['"]?\s*\)""", lambda m: "url(#"+local(m[1])+")", value)
    # Resolve simple exported CSS before insertion, so neither IDs nor selectors leak.
    rules, var_map = [], {}
    for parent in root.iter():
        for e in list(parent):
            if tag(e) != "style": continue
            css = re.sub(r"/\*.*?\*/", "", e.text or "", flags=re.S)
            if "@" in css: raise ValueError(f"{aid}: expand CSS at-rules before import")
            for vn, vv in re.findall(r"(--[\w-]+)\s*:\s*([^;}{]+)", css): var_map[vn.strip()] = vv.strip()
            for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
                for selector in selectors.split(","):
                    sel = selector.strip()
                    if not re.fullmatch(r"[.#]?[\w-]+|\*|:root", sel):
                        raise ValueError(f"{aid}: expand complex CSS selector {sel!r} before import")
                    if sel != ":root":
                        rules.append((2 if sel.startswith("#") else 1 if sel.startswith(".") else 0, sel, body))
            parent.remove(e)
    rules.sort(key=lambda rule: rule[0])
    cmap = {norm_color(k, var_map): norm_color(v, var_map) for k, v in (color_map or {}).items() if norm_color(k, var_map) and norm_color(v, var_map)}
    keep = {norm_color(c, var_map) for c in (preserve_colors or []) if norm_color(c, var_map)}
    def _remap(val: str) -> str:
        hx = norm_color(val, var_map)
        return cmap[hx] if (hx and hx in cmap and hx not in keep) else resolve_css_var(val, var_map)
    for e in root.iter():
        selectors = {"*", tag(e), "#"+e.get("id",""), *("."+s for s in e.get("class","").split())}
        styles = [b for _, s, b in rules if s in selectors]
        if styles: e.set("style", ";".join(styles+[e.get("style","")]))
        if cmap or var_map:
            for attr in ("fill", "stroke", "stop-color", "flood-color"):
                if e.get(attr): e.set(attr, _remap(e.get(attr)))
            if e.get("style"):
                e.set("style", re.sub(r"(?i)\b(fill|stroke|stop-color|flood-color)\s*:\s*([^;]+)", lambda m: f"{m[1]}:{_remap(m[2])}", e.get("style")))
        if e.get("class"):
            e.set("class"," ".join(sid+"_"+s for s in e.get("class").split()))
        if e.get("id"):
            e.set("id",local(e.get("id")))
        for key, value in e.attrib.items():
            if key.split("}")[-1] == "href":
                if value.startswith("#"):
                    e.set(key, "#"+local(value[1:]))
                elif not value.startswith("data:"):
                    raise ValueError(f"{aid}: package external reference {value!r} first")
            elif key in ("aria-labelledby", "aria-describedby"):
                e.set(key, " ".join(local(k) for k in value.split()))
            elif "url(" in value:
                e.set(key, urls(value))
    ns = root.tag[:-3]
    symbol = ET.Element(ns+"symbol", id=sid, viewBox=vb,
                        preserveAspectRatio=root.get("preserveAspectRatio","xMidYMid meet"))
    root.tag = ns+"g"
    for key in ("x","y","width","height","viewBox","preserveAspectRatio","version"):
        root.attrib.pop(key,None)
    symbol.append(root)
    defs.append(symbol)
    return sid


def instances(root, css, info):
    """Expand rendered uses per occurrence. Keep source IDs separate from use counts."""
    by_id = {e.get("id"): e for e in root.iter() if e.get("id")}
    active, text = set(), []
    assets, nodes, drawn = Counter(), Counter(), Counter()
    links, stages, labels, role_styles = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    rules, var_map = {}, {}
    for vn, vv in re.findall(r"(--[\w-]+)\s*:\s*([^;}{]+)", css): var_map[vn.strip()] = vv.strip()
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]+)\}", css):
        for key in selectors.split(","): rules[key.strip()] = body

    def _own_style(e):
        style = {k.lower(): v for k, v in e.attrib.items()}
        selectors = [e.tag.split("}")[-1], *("."+c for c in e.get("class","").split()), "#"+e.get("id","")]
        for body in [*(rules[s] for s in selectors if s in rules), e.get("style","")]:
            for k, v in re.findall(r"([\w-]+)\s*:\s*([^;!]+)", body): style[k.lower()] = v.strip()
        return style

    def hidden(e):
        style = _own_style(e)
        return (style.get("display") == "none" or style.get("visibility") in ("hidden", "collapse")
                or re.fullmatch(r"(?:0+\.?0*|\.0+)%?", style.get("opacity","").strip()))

    def label(e):
        chunks = [e.text or ""]
        for child in e:
            if child.tag.split("}")[-1] in ("tspan","textPath","a") and not hidden(child): chunks.append(label(child))
            chunks.append(child.tail or "")
        return "".join(chunks)

    def _resolve_paint(raw, cur_color):
        if not raw: return None
        r = resolve_css_var(raw, var_map).strip().lower()
        return cur_color if r == "currentcolor" else norm_color(r, var_map)

    def visit(e, node="", asset="", trail=(), referenced=False, inh=None):
        tag = e.tag.split("}")[-1]
        if tag in ("defs","style","metadata","title","desc","clipPath","mask","pattern","marker") or hidden(e): return False
        if tag == "symbol" and not referenced: return False
        inh = dict(inh or {})
        own = _own_style(e)
        cur_color = norm_color(own.get("color"), var_map) or inh.get("color")
        eff = dict(inh)
        if cur_color: eff["color"] = cur_color
        for k in ("fill", "stroke", "font-family", "font-size"):
            if k in own and own[k].strip().lower() != "inherit": eff[k] = own[k]
        nid = e.get("data-node-id") or e.get("data-stage-id") or node
        aid = e.get("data-asset-id") or asset
        if (role := e.get("data-role")) and not trail:
            own_f = ("fill" in own and own["fill"].strip().lower() not in ("inherit", "currentcolor"))
            own_s = ("stroke" in own and own["stroke"].strip().lower() not in ("inherit", "currentcolor"))
            role_styles[role].append({
                "id": e.get("id") or "", "tag": tag,
                "fill": _resolve_paint(eff.get("fill"), cur_color), "stroke": _resolve_paint(eff.get("stroke"), cur_color),
                "own_fill": own_f, "own_stroke": own_s, "font_size": eff.get("font-size"),
            })
        href = e.get("href") or e.get("{http://www.w3.org/1999/xlink}href","")
        active.add(e)
        painted = tag in ("path","rect","ellipse","circle","line","polyline","polygon") or (tag == "image" and bool(href))
        if tag == "use" and href.startswith("#"):
            ref = href[1:]
            if ref in by_id and ref not in trail and len(trail) < 64:
                painted = visit(by_id[ref], nid, aid, trail+(ref,), True, eff)
                if painted and aid and (not trail or aid != asset): links[aid].append(ref)
        elif tag == "text":
            value = label(e).strip()
            if value:
                text.append(value)
                if nid: labels[nid].append(value)
                painted = bool(trail)
        else:
            for child in e: painted = visit(child, nid, aid, trail, False, eff) or painted
        if painted:
            if e.get("id"): drawn[e.get("id")] += 1
            if aid and aid != asset:
                assets[aid] += 1
                if nid: stages[nid].append(aid)
        if nid and nid != node and (painted or nid in labels): nodes[nid] += 1
        return painted

    visit(root)
    info.update(text_list=text, asset_id_counts=dict(assets), node_id_counts=dict(nodes),
                drawn_ids=dict(drawn), stage_assets=dict(stages), stage_texts=dict(labels),
                asset_links=dict(links), role_styles=dict(role_styles))
    return active


def check_role_styles(svg_probes: dict, configs: dict, errors: list[str], warnings: list[str]) -> None:
    """Hard-block only explicit cross-role swaps; downgrade inherited/local exceptions to warnings."""
    allowed: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    exempt_ids: set[str] = set()
    for cfg in configs.values():
        if not isinstance(cfg, dict): continue
        if isinstance(es := cfg.get("element_styles"), dict): exempt_ids.update(str(k) for k in es)
        for src in (cfg.get("roles"), (cfg.get("palette") or {}).get("roles") if isinstance(cfg.get("palette"), dict) else None,
                    (cfg.get("palette") or {}).get("role_map") if isinstance(cfg.get("palette"), dict) else None):
            if not isinstance(src, dict): continue
            for role, val in src.items():
                if isinstance(val, str) and (hx := norm_color(val)): allowed[role]["fill"].add(hx)
                elif isinstance(val, list):
                    for v in val:
                        if isinstance(v, str) and (hx := norm_color(v)): allowed[role]["fill"].add(hx)
                elif isinstance(val, dict):
                    if isinstance(val.get("exempt_ids"), list): exempt_ids.update(str(x) for x in val["exempt_ids"])
                    for attr in ("fill", "stroke"):
                        raw_v = val.get(attr)
                        for v in (raw_v if isinstance(raw_v, list) else [raw_v]):
                            if isinstance(v, str) and (hx := norm_color(v)): allowed[role][attr].add(hx)
    if not allowed: return
    neutrals = {"#000000", "#FFFFFF"}
    exclusive: dict[str, dict[str, str]] = {"fill": {}, "stroke": {}}
    for attr in ("fill", "stroke"):
        owners: dict[str, set[str]] = defaultdict(set)
        for r, amap in allowed.items():
            for hx in amap.get(attr, set()):
                if hx not in neutrals: owners[hx].add(r)
        for hx, rset in owners.items():
            if len(rset) == 1: exclusive[attr][hx] = next(iter(rset))
    role_fonts: dict[str, set[str]] = defaultdict(set)
    for fid, pr in svg_probes.items():
        for role, items in (pr.get("role_styles") or {}).items():
            if role not in allowed:
                warnings.append(f"[Check 14] {fid} undeclared data-role={role!r}; verify manually"); continue
            for it in items:
                if it.get("font_size"): role_fonts[role].add(str(it["font_size"]).strip())
                eid = it.get("id") or it.get("tag")
                if it.get("id") in exempt_ids: continue
                for attr in ("fill", "stroke"):
                    got, exp_set, is_own = it.get(attr), allowed[role].get(attr, set()), it.get(f"own_{attr}", False)
                    if not got or not exp_set or got in exp_set: continue
                    other = exclusive[attr].get(got)
                    if is_own and other and other != role:
                        errors.append(f"[Check 14] role color swap in {fid} ({role}/{eid} {attr}): got {got} (exclusive to {other!r}), expected {sorted(exp_set)}")
                    else:
                        warnings.append(f"[Check 14] {fid} role exception ({role}/{eid} {attr}): got {got}, declared {sorted(exp_set)}")
    for role, fset in role_fonts.items():
        if len(fset) > 1: warnings.append(f"[Check 14] cross-figure font-size drift for role {role!r}: {sorted(fset)}")


def inline_svg_assets(svg_path: Path, max_bytes: int = 256 * 1024, fallback_dirs: list[Path] | None = None) -> dict:
    mime_map = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
    text = svg_path.read_text(encoding="utf-8-sig")
    inlined, copied_large, skipped_large = 0, 0, []

    def _find_target(val: str) -> tuple[Path, bool]:
        primary = (svg_path.parent / val).resolve()
        if primary.exists() and primary.stat().st_size > 0: return primary, True
        for key in (val, Path(val).name):
            matches = {p for d in (fallback_dirs or []) if (p := (d / key).resolve()).is_file() and p.stat().st_size}
            if len(matches) == 1:
                return matches.pop(), False
            if matches:
                break  # Ambiguous basename. Report the broken link instead of picking a file.
        return primary, True

    def repl_img(m_tag: re.Match) -> str:
        if not m_tag.group(1): return m_tag.group(0)
        def repl_href(m_attr: re.Match) -> str:
            nonlocal inlined, copied_large
            attr_name, quote, val = m_attr.group(1), m_attr.group(2), m_attr.group(3)
            if val.startswith(("data:", "#")) or "://" in val: return m_attr.group(0)
            target, is_primary = _find_target(val)
            ext = target.suffix.lower()
            if ext not in mime_map or not target.exists() or target.stat().st_size == 0: return m_attr.group(0)
            if target.stat().st_size > max_bytes:
                if not is_primary:
                    dst = svg_path.parent / "assets" / target.name
                    if not dst.resolve().is_relative_to(svg_path.parent.resolve()):
                        return m_attr.group(0)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if dst.exists() and dst.read_bytes() != target.read_bytes():
                        suffix = hashlib.sha256(target.read_bytes()).hexdigest()[:12]
                        dst = dst.with_name(f"{target.stem}-{suffix}{target.suffix}")
                        if dst.exists() and dst.read_bytes() != target.read_bytes():
                            return m_attr.group(0)
                    if not dst.exists(): shutil.copy2(target, dst)
                    copied_large += 1
                    return f"{attr_name}={quote}assets/{dst.name}{quote}"
                skipped_large.append(val); return m_attr.group(0)
            b64 = base64.b64encode(target.read_bytes()).decode("ascii")
            inlined += 1
            return f"{attr_name}={quote}data:{mime_map[ext]};base64,{b64}{quote}"
        return re.sub(r"((?:xlink:)?href)\s*=\s*([\"'])([^\"']+)\2", repl_href, m_tag.group(1))

    new_text = re.sub(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|(<image\b[^>]*>)", repl_img, text, flags=re.DOTALL)
    if new_text != text: svg_path.write_text(new_text, encoding="utf-8")
    return {"inlined": inlined, "copied_large": copied_large, "skipped_large": skipped_large}
