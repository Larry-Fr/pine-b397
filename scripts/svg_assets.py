"""Small standard-library helpers for self-contained, editable SVG assets."""
from __future__ import annotations

import base64
import hashlib
import shutil
from pathlib import Path
from collections import Counter, defaultdict
import re
import xml.etree.ElementTree as ET


def _norm_hex(color: str | None) -> str | None:
    if not color:
        return None
    c = color.strip().lower()
    if c.startswith("#"):
        h = c[1:]
        if len(h) in (3, 4) and all(ch in "0123456789abcdef" for ch in h):
            return None if (len(h) == 4 and h[3] == "0") else "#" + "".join(ch * 2 for ch in h[:3]).upper()
        if len(h) in (6, 8) and all(ch in "0123456789abcdef" for ch in h):
            return None if (len(h) == 8 and h[6:8] == "00") else "#" + h[:6].upper()
    return None


def asset_prefix(aid: str) -> str:
    """Keep generated XML IDs and CSS selectors stable across additions."""
    stem = re.sub("[^a-zA-Z0-9_-]+", "_", aid).strip("_")[:36]
    return "a_" + stem + "_" + hashlib.sha256(aid.encode()).hexdigest()[:10]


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
    rules = []
    for parent in root.iter():
        for e in list(parent):
            if tag(e) != "style":
                continue
            css = re.sub(r"/\*.*?\*/", "", e.text or "", flags=re.S)
            if "@" in css:
                raise ValueError(f"{aid}: expand CSS at-rules before import")
            for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
                for selector in selectors.split(","):
                    sel = selector.strip()
                    if not re.fullmatch(r"[.#]?[\w-]+|\*", sel):
                        raise ValueError(f"{aid}: expand complex CSS selector {sel!r} before import")
                    rules.append((2 if sel.startswith("#") else 1 if sel.startswith(".") else 0, sel, body))
            parent.remove(e)
    rules.sort(key=lambda rule: rule[0])
    cmap = {_norm_hex(k): _norm_hex(v) for k, v in (color_map or {}).items() if _norm_hex(k) and _norm_hex(v)}
    keep = {_norm_hex(c) for c in (preserve_colors or []) if _norm_hex(c)}
    def _remap(val):
        hx = _norm_hex(val)
        return cmap[hx] if (hx and hx in cmap and hx not in keep) else val
    for e in root.iter():
        selectors = {"*", tag(e), "#"+e.get("id",""), *("."+s for s in e.get("class","").split())}
        styles = [b for _, s, b in rules if s in selectors]
        if styles:
            e.set("style", ";".join(styles+[e.get("style","")]))
        if cmap:
            for attr in ("fill", "stroke"):
                if e.get(attr):
                    e.set(attr, _remap(e.get(attr)))
            if e.get("style"):
                e.set("style", re.sub(r"(?i)\b(fill|stroke)\s*:\s*([^;]+)", lambda m: f"{m[1]}:{_remap(m[2])}", e.get("style")))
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
    rules = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]+)\}", css):
        for key in selectors.split(","):
            rules[key.strip()] = body

    def _computed(e):
        style = {k.lower(): v for k, v in e.attrib.items()}
        selectors = [e.tag.split("}")[-1], *("."+c for c in e.get("class","").split()), "#"+e.get("id","")]
        for body in [*(rules[s] for s in selectors if s in rules), e.get("style","")]:
            for k, v in re.findall(r"([\w-]+)\s*:\s*([^;!]+)", body):
                style[k.lower()] = v.strip()
        return style

    def hidden(e):
        style = _computed(e)
        return (style.get("display") == "none" or style.get("visibility") in ("hidden", "collapse")
                or re.fullmatch(r"(?:0+\.?0*|\.0+)%?", style.get("opacity","").strip()))

    def label(e):
        chunks = [e.text or ""]
        for child in e:
            if child.tag.split("}")[-1] in ("tspan","textPath","a") and not hidden(child):
                chunks.append(label(child))
            chunks.append(child.tail or "")
        return "".join(chunks)

    def visit(e, node="", asset="", trail=(), referenced=False):
        tag = e.tag.split("}")[-1]
        if tag in ("defs","style","metadata","title","desc","clipPath","mask","pattern","marker") or hidden(e):
            return False
        if tag == "symbol" and not referenced:
            return False
        nid = e.get("data-node-id") or e.get("data-stage-id") or node
        aid = e.get("data-asset-id") or asset
        if (role := e.get("data-role")) and not trail:
            st = _computed(e)
            role_styles[role].append({"id": e.get("id") or "", "tag": tag, "fill": _norm_hex(st.get("fill")), "stroke": _norm_hex(st.get("stroke"))})
        href = e.get("href") or e.get("{http://www.w3.org/1999/xlink}href","")
        active.add(e)
        painted = tag in ("path","rect","ellipse","circle","line","polyline","polygon") or (tag == "image" and bool(href))
        if tag == "use" and href.startswith("#"):
            ref = href[1:]
            if ref in by_id and ref not in trail and len(trail) < 64:
                painted = visit(by_id[ref], nid, aid, trail+(ref,), True)
                if painted and aid and (not trail or aid != asset):
                    links[aid].append(ref)
        elif tag == "text":
            value = label(e).strip()
            if value:
                text.append(value)
                if nid:
                    labels[nid].append(value)
                # A node caption alone cannot prove its icon was placed.
                painted = bool(trail)
        else:
            for child in e:
                painted = visit(child, nid, aid, trail) or painted
        if painted:
            if e.get("id"):
                drawn[e.get("id")] += 1
            if aid and aid != asset:
                assets[aid] += 1
                if nid:
                    stages[nid].append(aid)
        if nid and nid != node and (painted or nid in labels):
            nodes[nid] += 1
        return painted

    visit(root)
    info.update(text_list=text, asset_id_counts=dict(assets), node_id_counts=dict(nodes),
                drawn_ids=dict(drawn), stage_assets=dict(stages), stage_texts=dict(labels),
                asset_links=dict(links), role_styles=dict(role_styles))
    return active


def check_role_styles(svg_probes: dict, configs: dict, errors: list[str], warnings: list[str]) -> None:
    """Validate explicit data-role fill/stroke bindings against declared style_config roles."""
    spec: dict[str, dict[str, str]] = {}
    for k, cfg in configs.items():
        if not isinstance(cfg, dict):
            continue
        sources = [cfg.get("roles"), (cfg.get("palette") or {}).get("roles") if isinstance(cfg.get("palette"), dict) else None,
                   (cfg.get("palette") or {}).get("role_map") if isinstance(cfg.get("palette"), dict) else None]
        for src in sources:
            if not isinstance(src, dict):
                continue
            for role, val in src.items():
                if isinstance(val, str) and (hx := _norm_hex(val)):
                    spec.setdefault(role, {})["fill"] = hx
                elif isinstance(val, dict):
                    for attr in ("fill", "stroke"):
                        if isinstance(val.get(attr), str) and (hx := _norm_hex(val[attr])):
                            spec.setdefault(role, {})[attr] = hx
    if not spec:
        return
    for fid, pr in svg_probes.items():
        for role, items in (pr.get("role_styles") or {}).items():
            if role not in spec:
                warnings.append(f"[Check 14] {fid} undeclared data-role={role!r}; verify manually")
                continue
            for item in items:
                for attr, exp in spec[role].items():
                    got = item.get(attr)
                    if got and got != exp:
                        eid = item.get("id") or item.get("tag")
                        errors.append(f"[Check 14] role color mismatch in {fid} ({role}/{eid} {attr}): expected {exp}, got {got}")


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
