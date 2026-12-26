"""Input aliases, delivery schemas and series coverage for fig_kit."""
from __future__ import annotations

import hashlib, json, re, unicodedata
from collections import Counter
from pathlib import Path
from typing import Any
from media_probe import norm_text

SCHEMA_META = {"allOf", "$schema", "$id", "title", "description", "type", "properties", "required", "additionalProperties", "items", "enum", "default", "examples"}
CONFIG_KEYS = {"style_config", "style_configuration", "style_manifest", "reusable_config", "style", "asset_mapping", "asset_map", "asset_to_stage_mapping", "assets"}
EXCLUDED_KEYS, EXCLUDED_PREFIXES = {"limits", "uncertainty", "warnings", "errors", "notes", "logs"}, ("missing", "source", "input", "reference")

def _load_json(path: Path) -> tuple[Any, str | None]:
    if not path.exists(): return None, f"file not found: {path}"
    try: return json.loads(path.read_text(encoding="utf-8-sig")), None
    except Exception as exc: return None, f"invalid JSON in {path}: {exc}"
def _resolve(raw: str, primary_dir: Path, fallback_dir: Path) -> Path:
    p = Path(raw)
    if p.is_absolute(): return p
    c1, c2 = primary_dir / p, fallback_dir / p
    return c1.resolve() if c1.exists() else (c2.resolve() if c2.exists() else c1.resolve())
def _find_key(obj: Any, names: tuple[str, ...]) -> Any:
    if isinstance(obj, dict):
        for n in names:
            if n in obj and obj[n] is not None: return obj[n]
        for k, v in obj.items():
            if k in ("inputs", "meta", "constraints", "config") and isinstance(v, dict) and (found := _find_key(v, names)) is not None: return found
    return None
def figure_rows(case: dict):
    """One interpretation of figure IDs and source paths for inspect and audit."""
    raw = _find_key(case, ("figures", "target_figures", "series", "existing_figures"))
    if isinstance(raw, dict): raw = [{"id": key, **(val if isinstance(val, dict) else {"path": val})} for key, val in raw.items()]
    for i, row in enumerate(raw if isinstance(raw, list) else [], 1):
        if isinstance(row, str): row = {"path": row}
        if not isinstance(row, dict): continue
        path = next((row[k] for k in ("path", "file", "svg", "png", "source") if isinstance(row.get(k), str) and row[k]), "")
        fid = next((str(row[k]) for k in ("id", "figure_id", "fig_id", "figure", "name") if row.get(k) not in (None, "")), Path(path).stem or f"fig_{i}")
        yield fid, path, row


def _classify_required_files(contract_obj: Any, case_obj: dict | None = None) -> tuple[list[str], list[str], list[str]]:
    raw: list[Any] = []
    for src in (contract_obj, case_obj):
        if isinstance(src, dict) and isinstance(src.get("required_files"), list): raw.extend(src["required_files"])
    lit, globs, tmpls, seen = [], [], [], set()
    for item in raw:
        if isinstance(item, dict) and (item.get("required") is False or item.get("optional") is True): continue
        p = item.strip() if isinstance(item, str) else (str(item.get("path") or item.get("file") or "").strip() if isinstance(item, dict) else "")
        p = re.sub(r"^(?:/app/output/|app/output/|\./)+", "", p)
        if not p or p in seen: continue
        seen.add(p)
        if re.search(r"[{}<>]|\.\.\.|%\d*d|\s", p): tmpls.append(p)
        elif any(ch in p for ch in "*?["): globs.append(p)
        else: lit.append(p)
    return lit, globs, tmpls


def unwrap_output_contract(contract_obj: Any, case_obj: dict | None = None) -> dict:
    req, ftypes, cfg_files, expects_png = [], {}, [], False
    lit_files, glob_pats, tmpl_paths = _classify_required_files(contract_obj, case_obj)
    def scan(node: Any, prefix: str = "") -> None:
        nonlocal expects_png
        if isinstance(node, dict):
            for sub in (node.get("allOf") if isinstance(node.get("allOf"), list) else []): scan(sub, prefix)
            for r in (node.get("required") if isinstance(node.get("required"), list) else []):
                if isinstance(r, str) and not prefix and r not in req: req.append(r)
            if isinstance(props := node.get("properties"), dict):
                for k, v in props.items():
                    if k in SCHEMA_META: continue
                    if not prefix: ftypes[k] = str(v.get("type", "any") if isinstance(v, dict) else "any")
                    if k in CONFIG_KEYS or "config" in k.lower() or "mapping" in k.lower():
                        if k not in cfg_files: cfg_files.append(k)
                    if "png" in k.lower() and k in (node.get("required") or []): expects_png = True
                    scan(v, f"{prefix}.{k}" if prefix else k)
            elif "properties" not in node and "type" not in node:
                for k, v in node.items():
                    if k in SCHEMA_META or k == "required_files": continue
                    if not prefix:
                        if k not in req and not k.startswith("optional"): req.append(k)
                        ftypes[k] = type(v).__name__ if v is not None else "any"
                    if k in CONFIG_KEYS or (isinstance(v, str) and v.lower().endswith(".json")):
                        cfg_files.append(v if isinstance(v, str) and v.lower().endswith(".json") else k)
                    if not k.startswith("optional") and ("png" in k.lower() or (isinstance(v, str) and ".png" in v.lower())): expects_png = True
                    if isinstance(v, (dict, list)): scan(v, f"{prefix}.{k}" if prefix else k)
            if isinstance(node.get("items"), dict): scan(node["items"], f"{prefix}[]")
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, str):
                    if not prefix and item not in req: req.append(item)
                    if "png" in item.lower(): expects_png = True
                elif isinstance(item, dict): scan(item, prefix)
    if contract_obj is None: raw_fmt, req = "none", ["case_id", "status", "figures"]
    elif isinstance(contract_obj, list): raw_fmt = "list"; scan(contract_obj)
    elif isinstance(contract_obj, dict) and (isinstance(contract_obj.get("required_fields"), list) or
          (isinstance(contract_obj.get("required"), list) and not {"properties","allOf","$schema","type"} & contract_obj.keys())):
        # Human descriptions and lists of allowed statuses are not example values.
        raw_fmt = "required_fields"
        req = list(dict.fromkeys(k for k in contract_obj.get("required_fields",contract_obj.get("required")) if isinstance(k, str)))
        expects_png = any("png" in k.lower() for k in req)
        for k in req:
            v = contract_obj.get(k)
            if k in CONFIG_KEYS:
                cfg_files.append(v if isinstance(v, str) and v.endswith(".json") else k)
            if isinstance(v, dict) and isinstance(v.get("type"), str):
                ftypes[k] = v["type"]
            elif isinstance(v, str) and v in ("object", "array", "string", "number", "integer", "boolean"):
                ftypes[k] = v
    elif isinstance(contract_obj, dict):
        raw_fmt = "json_schema" if any(k in contract_obj for k in ("$schema", "properties", "required", "allOf")) else "dict"; scan(contract_obj)
    else: raw_fmt = "none"
    if any(Path(p).suffix.lower() == ".png" for p in lit_files + glob_pats): expects_png = True
    if isinstance(case_obj, dict) and isinstance(case_obj.get("expects_png_preview"), bool): expects_png = case_obj["expects_png_preview"]
    cdict = contract_obj if isinstance(contract_obj, dict) else {}
    props = cdict.get("properties") if isinstance(cdict.get("properties"), dict) else {}
    allowed_statuses = (props.get("status") or {}).get("enum") if isinstance(props.get("status"), dict) else (cdict.get("status") if raw_fmt == "required_fields" and isinstance(cdict.get("status"), list) else [])
    strict_keys = sorted(props.keys()) if (cdict.get("additionalProperties") is False and props) else []
    return {"raw_format": raw_fmt, "required_fields": req, "required_files": lit_files + glob_pats + tmpl_paths,
            "literal_files": lit_files, "glob_patterns": glob_pats, "template_paths": tmpl_paths,
            "allowed_statuses": allowed_statuses or [], "strict_keys": strict_keys,
            "field_types": ftypes, "explicit_config_files": list(dict.fromkeys(cfg_files)), "expects_png_preview": expects_png}


def check_required_files(contract: dict, res_obj: dict, res_path: Path, cwd: Path, honest_partial: bool, no_renderer: bool, errors: list[str], warnings: list[str]) -> None:
    excuse = json.dumps([res_obj.get("limits"), res_obj.get("uncertainty")], ensure_ascii=False).lower()
    for rel in contract.get("literal_files") or []:
        if Path(rel).name == res_path.name and (res_path.parent / rel).resolve() == res_path.resolve(): continue
        target = _resolve(rel, res_path.parent, cwd)
        if not target.is_file() or target.stat().st_size == 0:
            if target.suffix.lower() == ".png" and honest_partial and no_renderer: warnings.append(f"[Check 15] missing required PNG {rel} exempted (no renderer)")
            elif honest_partial and (rel.lower() in excuse or Path(rel).stem.lower() in excuse): warnings.append(f"[Check 15] missing required file {rel} exempted by partial limits")
            else: errors.append(f"[Check 2] missing required file: {rel}")
    for pat in contract.get("glob_patterns") or []:
        if not any(p.is_file() and p.stat().st_size > 0 for p in res_path.parent.glob(pat)):
            if Path(pat).suffix.lower() == ".png" and honest_partial and no_renderer: warnings.append(f"[Check 15] required PNG pattern {pat} exempted (no renderer)")
            else: errors.append(f"[Check 2] no files matched required pattern: {pat}")
    for tpl in contract.get("template_paths") or []:
        warnings.append(f"[Check 2] template required_files entry needs manual/figure coverage check: {tpl}")

def extract_audit_targets(result_obj: dict, result_dir: Path, cwd: Path) -> dict:
    artifacts, fig_items, configs, seen, invalid = [], [], {}, set(), []
    def add_art(fpath: str, raw: str, fig_id: str | None = None) -> Path:
        p = _resolve(raw, result_dir, cwd)
        if p not in seen: seen.add(p); artifacts.append({"field_path": fpath, "raw": raw, "path": p, "ext": p.suffix.lower(), "fig_id": fig_id})
        return p
    def walk(node: Any, fpath: str, cur_fig: str | None = None) -> None:
        if isinstance(node, dict):
            fid = node.get("fig_id") or node.get("figure_id") or node.get("id") or cur_fig
            svg_p = png_p = None
            for sk in ("svg", "svg_path", "editable_svg", "path", "file"):
                if isinstance(v := node.get(sk), str) and v.strip().lower().endswith(".svg"):
                    svg_p = add_art(f"{fpath}.{sk}" if fpath else sk, v.strip(), str(fid) if fid else None); break
            for pk in ("png", "png_path", "preview_png", "render_png", "preview", "path", "file"):
                if isinstance(v := node.get(pk), str) and v.strip().lower().endswith(".png"):
                    png_p = add_art(f"{fpath}.{pk}" if fpath else pk, v.strip(), str(fid) if fid else None); break
            if svg_p or png_p: fig_items.append({"id": str(fid or (svg_p or png_p).stem), "svg": svg_p, "png": png_p})
            for k, v in node.items():
                kl = k.lower()
                if kl in EXCLUDED_KEYS or kl.startswith(EXCLUDED_PREFIXES) or v is None or v == "": continue
                sub = f"{fpath}.{k}" if fpath else k
                if kl in CONFIG_KEYS:
                    if isinstance(v, dict):
                        configs[k] = v
                        if kl != "reusable_config":
                            continue
                    elif isinstance(v, str) and v.strip().lower().endswith(".json"):
                        cp = _resolve(v.strip(), result_dir, cwd); add_art(sub, v.strip())
                        loaded, err = _load_json(cp)
                        if isinstance(loaded, dict) and loaded:
                            configs[k] = loaded
                        elif cp.is_file() and (err or not isinstance(loaded, list) or not loaded):
                            invalid.append(f"[Check 3] invalid or empty configuration: {v}")
                        continue
                walk(v, sub, str(k) if not fid and isinstance(v, dict) else (str(fid) if fid else None))
        elif isinstance(node, list):
            for i, item in enumerate(node): walk(item, f"{fpath}[{i}]", cur_fig)
        elif isinstance(node, str) and node.strip().lower().endswith((".svg", ".png")):
            p = add_art(fpath, node.strip(), cur_fig)
            if not any(fi["svg"] == p or fi["png"] == p for fi in fig_items):
                fig_items.append({"id": str(cur_fig or p.stem), "svg": p if p.suffix.lower() == ".svg" else None, "png": p if p.suffix.lower() == ".png" else None})
    walk(result_obj, "")
    return {"artifacts": artifacts, "figure_items": fig_items, "configs": configs, "errors": invalid}


def _merge_fig_constraints(case_obj: dict) -> tuple[Any, dict, dict]:
    pt, ec, ar = _find_key(case_obj, ("preserve", "preserved_content", "preserved_texts", "locked_content")), _find_key(case_obj, ("expected_node_count", "expected_node_counts", "keep_nodes")), _find_key(case_obj, ("asset_requirements",))
    pt_d = dict(pt) if isinstance(pt, dict) else ({} if pt is None else pt)
    ec_d, ar_d = dict(ec) if isinstance(ec, dict) else {}, dict(ar) if isinstance(ar, dict) else {}
    for fid, _, item in figure_rows(case_obj):
        if (f_pt := item.get("preserved_texts") or item.get("keep_texts") or item.get("preserve")) and isinstance(pt_d, dict) and fid not in pt_d: pt_d[fid] = f_pt if isinstance(f_pt, list) else [str(f_pt)]
        if isinstance(f_ec := item.get("expected_node_count") or item.get("node_count"), int) and fid not in ec_d: ec_d[fid] = f_ec
        if isinstance(f_ar := item.get("asset_requirements") or item.get("required_assets"), dict) and fid not in ar_d: ar_d[fid] = f_ar
    return pt_d, ec_d, ar_d


def _parse_asset_entries(raw_assets: Any) -> list[tuple[str, str]]:
    path_of = lambda obj: str(obj.get("path") or obj.get("source") or obj.get("file") or "") if isinstance(obj, dict) else str(obj or "")
    if isinstance(raw_assets, dict): return [(str(k), path_of(v)) for k, v in raw_assets.items()]
    entries = []
    for i, item in enumerate(raw_assets if isinstance(raw_assets, list) else []):
        if not isinstance(item, (str, dict)): continue
        path = path_of(item)
        aid = (item.get("id") or item.get("asset_id") or item.get("name")) if isinstance(item, dict) else None
        entries.append((str(aid or Path(path).stem or f"asset_{i}"), path))
    return entries


def _type_matches(val: Any, expected: str) -> bool:
    mp = {"array": list, "list": list, "object": dict, "dict": dict, "string": str, "str": str, "boolean": bool, "bool": bool}
    e = expected.lower()
    if e in mp: return isinstance(val, mp[e])
    if e in ("integer", "int"): return isinstance(val, int) and not isinstance(val, bool)
    if e in ("number", "float"): return isinstance(val, (int, float)) and not isinstance(val, bool)
    return True


def _matches(text, labels):
    """Count complete numeric tokens, without inventing a number across two labels."""
    def normalized(value):
        value = unicodedata.normalize("NFKC", str(value))
        return norm_text(re.sub(r"(?<=\d)\s+(?=\d)", "\u200b", value))
    needle = normalized(text)
    if not needle:
        return 0
    left = r"(?<![\d.+-])" if needle[0].isdigit() else ""
    right = r"(?!\d|\.\d)" if needle[-1].isdigit() else ""
    if re.match(r"[+-]?\d", needle) and re.search(r"[A-Za-zμΩ%]$", needle):
        # An extra denominator changes the unit. A slash before another reading does not.
        right = r"(?![A-Za-zμΩ]|[/⁄·⋅][A-Za-zμΩ])"
    pattern = re.compile(left + re.escape(needle) + right)
    hits = sum(len(pattern.findall(normalized(t))) for t in labels)
    if hits or re.search(r"\d", needle):
        return hits
    return int(needle in norm_text("".join(labels)))


def check_texts(expected, probes, errors):
    if isinstance(expected, list) and probes:
        expected = {None: expected}
    for fid, items in expected.items() if isinstance(expected, dict) else []:
        if not isinstance(items, list) or (fid is not None and fid not in probes):
            continue
        labels = probes[fid]["text_list"] if fid is not None else [t for p in probes.values() for t in p["text_list"]]
        for text, count in Counter(str(t) for t in items if isinstance(t, (str, int, float)) and str(t).strip()).items():
            if _matches(text, labels) < count:
                errors.append(f"[Check 9] preserved_text missing in {fid or 'series'}: {text} (need {count})")


def _stage_rows(raw):
    if isinstance(raw, dict):
        for sid, val in raw.items(): yield str(sid), val if isinstance(val, dict) else {"asset_id": val}
    elif isinstance(raw, list):
        for val in raw:
            if isinstance(val, dict) and (sid := val.get("stage_id", val.get("id"))) is not None: yield str(sid), val


def check_stages(case, probes, configs, waived, errors, warnings, output_dir=None):
    """Reject explicit contradictions; don't demand annotations on a retained original."""
    mapping = configs.get("asset_mapping") or configs.get("asset_to_stage_mapping") or configs.get("asset_map") or {}
    assets = mapping.get("assets")
    figures = mapping.get("figures")
    symbols = {v["symbol_id"] for v in assets.values()
               if isinstance(v, dict) and isinstance(v.get("symbol_id"), str)} if isinstance(assets, dict) else set()
    for aid, entry in assets.items() if isinstance(assets, dict) and output_dir else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("file"), str) or not entry["file"]:
            continue
        name, digest = entry["file"], str(entry.get("sha256", "")).lower()
        if not (entry.get("source") or digest):
            continue  # A lone filename can refer to an input rather than a packaged copy.
        try:
            path = (output_dir / name).resolve()
            if not path.is_relative_to(output_dir):
                warnings.append(f"[Check 3] verify external asset {aid}: {name}")
            elif not path.is_file() or not path.stat().st_size:
                errors.append(f"[Check 3] missing packaged asset {aid}: {name}")
            elif re.fullmatch("[0-9a-f]{64}", digest) and hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                errors.append(f"[Check 3] sha256 mismatch for {aid}: {name}")
        except (OSError, ValueError) as exc:
            errors.append(f"[Check 3] unreadable asset {aid}: {exc}")
    for fid, _, row in figure_rows(case):
        pr = probes.get(fid)
        if not pr or not pr.get("valid"):
            continue
        for aid, refs in pr["asset_links"].items():
            entry = assets.get(aid) if isinstance(assets, dict) else None
            symbol = entry.get("symbol_id") if isinstance(entry, dict) else None
            wrong = [r for r in refs if r != symbol]
            if symbol and wrong:
                # A removed definition can leave an apparently valid use of another asset.
                target = errors if symbol in pr["all_ids"] or symbols.intersection(wrong) else warnings
                target.append(f"[Check 10] {fid}/{aid} expects #{symbol}, found {wrong[:4]}")
        ledger = figures.get(fid) if isinstance(figures, dict) else None
        planned = dict(_stage_rows(row.get("stages")))
        if not planned:
            continue
        if isinstance(ledger, dict):
            centers = {sid: p.get("center") for sid, p in _stage_rows(ledger.get("placements"))}
            for start, end, dx, dy in pr.get("arrows", []):
                a, b = centers.get(start), centers.get(end)
                if all(isinstance(c, list) and len(c) == 2 and all(isinstance(n,(int,float)) for n in c)
                       for c in (a, b)) and dx*(b[0]-a[0]) + dy*(b[1]-a[1]) < 0:
                    warnings.append(f"[Check 17] verify {fid} arrow {start} -> {end} against placement centers")
            for key in ("placements", "stages", "stage_to_asset"):
                for sid, item in _stage_rows(ledger.get(key)):
                    req = planned.get(sid, {}).get("asset_id")
                    if req and item.get("asset_id") not in (req, None):
                        errors.append(f"[Check 10] mapping {fid}/{sid}: expected {req}, found {item['asset_id']}")
        unknown = []
        for sid, item in planned.items():
            req = item.get("asset_id")
            seen = pr["stage_assets"].get(sid, [])
            if req and seen and req not in seen:
                errors.append(f"[Check 10] stage {fid}/{sid}: expected {req}, found {seen}")
            elif req and not seen and req not in waived:
                unknown.append(sid)
            labels = pr["stage_texts"].get(sid, [])
            value = item.get("value")
            if labels and value is not None and not _matches(value, labels):
                other = [k for k, v in pr["stage_texts"].items() if k != sid and _matches(value, v)]
                if other:
                    errors.append(f"[Check 9] {fid}/{sid} value {value} found at {other}")
                else:
                    warnings.append(f"[Check 9] verify {fid}/{sid} value {value}")
        if unknown:
            warnings.append(f"[Check 10] verify stage assignments manually in {fid}: {unknown[:8]}")

def _check_series(case, result, targets, exempt_png, errors):
    # Check the declared delivery collection, never count a config or asset as a figure.
    contract = case.get("output_contract") or {}
    schema = contract if isinstance(contract, dict) else {}
    props = schema.get("properties") or {}
    states = (props.get("status") or {}).get("enum") if isinstance(props.get("status"), dict) else None
    if isinstance(schema.get("required_fields", schema.get("required")), list) and isinstance(schema.get("status"), list):
        states = schema["status"]
    if states and result.get("status") not in states:
        errors.append("[Check 2] status outside declared enum")
    if schema.get("additionalProperties") is False and props:
        for field in result.keys() - props.keys():
            errors.append(f"[Check 2] unexpected field: {field}")
    expected = {fid for fid, _, row in figure_rows(case)
                if any(k in row for k in ("id", "figure_id", "fig_id"))
                and row.get("operation") not in ("remove", "exclude", "retire")}
    if not _find_key(case, ("figures", "target_figures", "series")):
        expected.clear()  # Existing figures can be references only.
    key = next((k for k in ("figures", "generated_artifacts", "unified_figures") if isinstance(result.get(k), list)), None)
    if not key:
        if expected and not targets["figure_items"]:
            errors.append("[Check 2] no figures delivered")
        return
    rows = result[key]
    desc = props.get(key) or {}
    item = desc.get("items") if isinstance(desc, dict) else None
    template = schema.get(key)
    fields = item.get("required", []) if isinstance(item, dict) else []
    if isinstance(template, list) and template and isinstance(template[0], dict):
        fields = [k for k in template[0] if not k.startswith("optional")]
    seen = set()
    if not rows:
        errors.append(f"[Check 2] empty {key}")
    if rows and all(isinstance(r,str) for r in rows):
        # Path arrays have no explicit IDs. Filenames need not equal figure IDs.
        paths = [Path(r) for r in rows]
        if any(p.suffix.lower() not in (".svg",".png") for p in paths):
            errors.append(f"[Check 2] invalid image path in {key}")
        if len(set(paths)) < len(paths):
            errors.append(f"[Check 2] duplicate image path in {key}")
        expected_n = sum(row.get("operation") not in ("remove","exclude","retire") for _,_,row in figure_rows(case))
        if _find_key(case, ("figures","target_figures","series")) and len(paths) < expected_n:
            errors.append(f"[Check 2] expected {expected_n} figures, got {len(paths)}")
        if fields:
            errors.append(f"[Check 2] {key} requires objects with fields: {fields}")
        return
    for i, row in enumerate(rows):
        if isinstance(row, str) and row.lower().endswith((".svg", ".png")):
            seen.add(Path(row).stem)
            continue
        if not isinstance(row, dict):
            errors.append(f"[Check 2] invalid {key}[{i}]")
            continue
        fid = str(row.get("fig_id") or row.get("figure_id") or row.get("id") or "")
        if fid and fid in seen:
            errors.append(f"[Check 2] duplicate figure id: {fid}")
        seen.add(fid)
        if not any(isinstance(row.get(k), str) and row[k].lower().endswith((".svg", ".png")) for k in
                   ("svg", "svg_path", "editable_svg", "file", "path", "png", "png_path", "preview_png", "render_png", "preview")):
            errors.append(f"[Check 2] no image path in {key}[{i}]")
        for field in fields:
            if "png" in field.lower() and exempt_png:
                continue
            if row.get(field) in (None, ""):
                errors.append(f"[Check 2] missing {key}[{i}].{field}")
    for fid in sorted(expected - seen):
        errors.append(f"[Check 2] missing figure: {fid}")
