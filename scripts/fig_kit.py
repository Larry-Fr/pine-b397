#!/usr/bin/env python3
"""Scientific figure series skill CLI: inspect & audit (100% Python stdlib)."""
from __future__ import annotations

import argparse, json, re, sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path: sys.path.insert(0, str(SCRIPT_DIR))
from media_probe import (SAFE_CJK_FAMILIES, inline_svg_assets, norm_hex, norm_text, probe_env, probe_png, probe_svg, read_png_dimensions, render_svg_to_png, safe_name)  # noqa: E402
from series_contract import (
    _check_series, _find_key, _load_json, _merge_fig_constraints, _parse_asset_entries,
    _resolve, _type_matches, check_required_files, check_stages, check_texts, extract_audit_targets, figure_rows, unwrap_output_contract,
)
from svg_assets import asset_prefix, check_role_styles


def _find_resources(case_dir: Path, workdir: Path) -> tuple[bool, str]:
    for base in dict.fromkeys((case_dir, case_dir.parent, case_dir.parent.parent, workdir, workdir.parent, SCRIPT_DIR.parent, Path("/app"), Path("/"))):
        cand = base / "environment" / "resources.yaml"
        if cand.exists():
            try: return True, cand.read_text(encoding="utf-8", errors="ignore")
            except OSError: return True, ""
    return False, ""

def _discover_configs(case_obj: dict, case_dir: Path, workdir: Path) -> list[dict]:
    cands, seen, out = [], set(), []
    for d in dict.fromkeys((case_dir, workdir)):
        for cn in ("style_config.json", "asset_mapping.json", "style_manifest.json", "reusable_config.json"): cands.append((d / cn, cn))
        if d.is_dir():
            for f in sorted(d.iterdir()):
                if f.is_file() and f.name != "case.json" and f.suffix.lower() in (".json", ".yaml", ".yml") and any(w in f.name.lower() for w in ("style", "asset", "mapping", "config")): cands.append((f, f.name))
    def _scan_refs(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str) and v.strip().lower().endswith((".json", ".yaml", ".yml")) and any(w in k.lower() for w in ("style", "asset", "mapping", "config")): cands.append((_resolve(v.strip(), case_dir, workdir), Path(v.strip()).name))
                elif isinstance(v, (dict, list)): _scan_refs(v)
        elif isinstance(obj, list):
            for v in obj: _scan_refs(v)
    _scan_refs(case_obj)
    for p, kind in cands:
        if (rp := p.resolve()) not in seen and rp.exists() and rp.is_file():
            seen.add(rp); out.append({"path": str(rp), "kind": kind, "excerpt": rp.read_text(encoding="utf-8", errors="ignore")[:600]})
    return out
def cmd_inspect(args: argparse.Namespace) -> int:
    case_path = Path(args.input).resolve()
    case_obj, err = _load_json(case_path)
    if err or not isinstance(case_obj, dict):
        print(json.dumps({"error": err or "case.json root must be object"}, ensure_ascii=False)); return 1
    case_dir, workdir = case_path.parent, (Path(args.workdir).resolve() if args.workdir else Path.cwd().resolve())
    task_path = Path(args.task).resolve() if args.task else (case_dir / "task.md")
    task_text = task_path.read_text(encoding="utf-8", errors="ignore") if task_path.exists() else ""
    res_found, res_text = _find_resources(case_dir, workdir)
    env = probe_env(res_text); env["resources_yaml_found"] = res_found
    case_id, contract, warnings = str(_find_key(case_obj, ("case_id", "id")) or case_path.stem), unwrap_output_contract(case_obj.get("output_contract"), case_obj), []
    figures: list[dict] = []
    for fid, p_str, item in figure_rows(case_obj):
        kind = item.get("operation") or item.get("revision") or item.get("kind") or item.get("status") or ("existing" if p_str else "new")
        fp = _resolve(p_str, case_dir, workdir) if p_str else None
        ex, ext = bool(fp and fp.exists() and fp.stat().st_size > 0), (fp.suffix.lower() if fp else "")
        figures.append({"id": fid, "path": str(fp) if fp else None, "exists": ex, "kind": kind,
                        "svg_probe": probe_svg(fp) if (ex and ext == ".svg") else None,
                        "png_probe": probe_png(fp) if (ex and ext in (".png", ".jpg", ".jpeg", ".webp")) else None})
    seen_assets, assets = set(), []
    def _mk_asset(aid: str, ap: Path, unreg: bool = False) -> dict:
        ex, ext = (ap.exists() and ap.stat().st_size > 0), ap.suffix.lower()
        svg_pr = probe_svg(ap) if (ex and ext == ".svg") else None
        d = {"id": aid, "safe_prefix": asset_prefix(aid), "path": str(ap), "exists": ex, "ext": ext, "size_bytes": ap.stat().st_size if ex else 0,
             "namespace_collision_risk": (svg_pr or {}).get("namespace_collision_risk", False), "svg_probe": svg_pr, "png_probe": probe_png(ap) if (ex and ext in (".png", ".jpg", ".jpeg", ".webp")) else None}
        if unreg: d["unregistered"] = True
        return d
    for aid, p_str in _parse_asset_entries(_find_key(case_obj, ("assets", "materials", "icons", "available_assets"))):
        if not p_str: continue
        ap = _resolve(p_str, case_dir, workdir); seen_assets.add(ap)
        if not (ap.exists() and ap.stat().st_size > 0): warnings.append(f"declared asset missing on disk: {p_str}")
        assets.append(_mk_asset(aid, ap))
    for adir in (case_dir / "assets", workdir / "assets"):
        if adir.is_dir():
            for f in sorted(adir.iterdir()):
                if f.is_file() and f.resolve() not in seen_assets and f.suffix.lower() in (".svg", ".png", ".jpg", ".jpeg", ".webp"):
                    seen_assets.add(f.resolve()); assets.append(_mk_asset(safe_name(f.stem), f.resolve(), True))
    ref_raw = _find_key(case_obj, ("reference_image", "reference_figures", "reference"))
    if isinstance(ref_raw, dict) and not ("source" in ref_raw or "path" in ref_raw):
        ref_raw = [v for v in ref_raw.values() if isinstance(v, str) and Path(v).suffix.lower() in
                   (".svg", ".png", ".jpg", ".jpeg", ".webp")]
    ref_list = ref_raw if isinstance(ref_raw, list) else ([ref_raw] if ref_raw else [])
    ref_styles = [{"path": str(rp), "exists": (ex := rp.exists() and rp.stat().st_size > 0),
                   "png_probe": probe_png(rp) if ex and rp.suffix.lower() != ".svg" else None,
                   "svg_probe": probe_svg(rp) if ex and rp.suffix.lower() == ".svg" else None}
                  for r in ref_list for name in [r.get("path") or r.get("source") if isinstance(r, dict) else r]
                  if isinstance(name, str) and name for rp in [_resolve(name, case_dir, workdir)]]
    existing_configs = _discover_configs(case_obj, case_dir, workdir)
    blob = (json.dumps(case_obj, ensure_ascii=False) + "\n" + task_text).lower()
    explicit_mode = str(case_obj.get("task_mode") or case_obj.get("mode") or case_obj.get("task_type") or "").lower()
    task_mode = next((m for m in ("batch_unify", "incremental_add_or_replace", "reference_transfer") if m in explicit_mode), None) or (
        "incremental_add_or_replace" if any(k in blob for k in ("incremental", "add_or_replace", "新增", "替换", "增补")) else
        "reference_transfer" if any(k in blob for k in ("reference", "参考图", "style_transfer")) else ("batch_unify" if figures else "unknown"))
    pt_d, ec_d, ar_d = _merge_fig_constraints(case_obj)
    mcolors = _find_key(case_obj, ("mandatory_colors",)) or []
    constraints = {"preserved_texts": pt_d, "expected_node_counts": ec_d, "mandatory_colors": mcolors,
                   "orientation": _find_key(case_obj, ("orientation",)), "asset_requirements": ar_d, "task_md_excerpt": task_text[:800]}
    pal_inferred, bg_inferred, vb_inferred, markers_inferred, prio = [], None, None, [], []
    styles = [(c["kind"], _load_json(Path(c["path"]))[0]) for c in existing_configs if c["kind"].endswith(".json")]
    for key, loaded in [("style", case_obj.get("style")), *styles]:
        if not isinstance(loaded, dict):
            continue
        palette = _collect_palette({key: loaded})
        pal_inferred.extend(sorted(palette))
        canvas = loaded.get("canvas")
        if isinstance(canvas, dict):
            bg_inferred = bg_inferred or norm_hex(canvas.get("background"))
        if isinstance(canvas, list) and len(canvas) == 2 and all(isinstance(n,(int,float)) and n > 0 for n in canvas):
            vb_inferred = vb_inferred or f"0 0 {canvas[0]} {canvas[1]}"
        if palette or canvas:
            prio.append(f"existing_config:{key}")
    if mcolors:
        pal_inferred = [norm_hex(str(c)) for c in mcolors if norm_hex(str(c))] + pal_inferred
        prio.append("mandatory_colors")
    def _absorb_probe(pr: dict | None, tag: str) -> None:
        nonlocal bg_inferred, vb_inferred
        if not pr: return
        bg_inferred = bg_inferred or pr.get("background_hex")
        pal_inferred.extend(pr.get("palette_hex_top") or pr.get("host_colors") or [])
        if pr.get("viewBox") and not vb_inferred: vb_inferred = pr.get("viewBox")
        markers_inferred.extend(pr.get("marker_ids") or []); prio.append(tag)
    for rs in ref_styles: _absorb_probe(rs.get("png_probe") or rs.get("svg_probe"), f"reference:{Path(rs['path']).name}")
    for fg in figures: _absorb_probe(fg.get("svg_probe") or fg.get("png_probe"), f"figure:{fg['id']}")
    inferred_baseline = {"source_priority": list(dict.fromkeys(prio)), "background_hex": bg_inferred or "#FFFFFF", "palette_hex": list(dict.fromkeys(pal_inferred))[:10], "recommended_font_family": env["recommended_font_family"], "canvas_viewbox": vb_inferred, "marker_ids": list(dict.fromkeys(markers_inferred))}
    known_ids = {f["id"].lower() for f in figures} | {Path(f["path"]).stem.lower() for f in figures if f.get("path")}
    aux_re = re.compile(r"(?:style_sheet|contact_sheet|preview|thumbnail)", re.I)
    var_re = re.compile(r"_(?:final|revised|v\d+|draft|fixed|preview|annotated)$", re.I)
    missing_req: list[str] = []
    for rf in contract.get("literal_files") or []:
        if Path(rf).suffix.lower() not in (".svg", ".png") or aux_re.search(rf): continue
        stem = Path(rf).stem.lower()
        base_stem = var_re.sub("", stem)
        if stem in known_ids or (base_stem != stem and base_stem in known_ids): continue
        missing_req.append(rf)
    contract["missing_required_figures"] = missing_req
    new_fig_plan: list[dict] = []
    if missing_req:
        has_img_gen = bool(env.get("image_gen_tools") or env.get("image_env_keys"))
        has_vec_assets = any(a.get("exists") for a in assets)
        by_stem: dict[str, list[str]] = {}
        for rf in missing_req: by_stem.setdefault(Path(rf).stem, []).append(rf)
        for stem, paths in by_stem.items():
            mode = "compose" if (has_vec_assets or not has_img_gen) else "image"
            item = {"figure_id": stem, "target_paths": paths, "suggested_mode": mode,
                    "style_lock": {"palette_hex": inferred_baseline["palette_hex"], "background_hex": inferred_baseline["background_hex"],
                                   "font_family": inferred_baseline["recommended_font_family"], "canvas_viewbox": inferred_baseline["canvas_viewbox"]},
                    "reference_paths": [r["path"] for r in ref_styles if r.get("exists")],
                    "available_assets": [a["id"] for a in assets if a.get("exists")]}
            new_fig_plan.append(item)
        if emit_path := getattr(args, "emit_image_requests", None):
            ep = Path(emit_path); ep.parent.mkdir(parents=True, exist_ok=True)
            ep.write_text(json.dumps({"case_id": case_id, "requests": new_fig_plan}, ensure_ascii=False, indent=2), encoding="utf-8")
    brief = getattr(args, "brief", False)
    if brief:
        constraints.pop("task_md_excerpt")
        env.pop("resources_yaml_excerpt",None)
        for cfg in existing_configs:
            cfg.pop("excerpt",None)
        for item in figures + assets + ref_styles:
            for key in ("svg_probe", "png_probe"):
                if item.get(key):
                    keep = ("valid","viewBox","width","height","error","reason","probe_status","background_hex",
                            "color_regions","host_colors","duplicate_ids","dangling_refs","host_fonts")
                    item[key] = {k:v for k,v in item[key].items() if k in keep and v not in (None, [], "")}
    report = dict(case_id=case_id, task_mode=task_mode, output_contract=contract, figures=figures, assets=assets,
                  reference_styles=ref_styles, existing_configs=existing_configs, inferred_style_baseline=inferred_baseline,
                  new_figure_plan=new_fig_plan, constraints=constraints, env=env, warnings=warnings)
    print(json.dumps(report, ensure_ascii=False, indent=None if brief else 2))
    return 0

def _collect_palette(configs: dict[str, dict]) -> set[str]:
    pal: set[str] = set()
    def scan(obj: Any) -> None:
        if isinstance(obj, str) and (hx := norm_hex(obj)): pal.add(hx)
        elif isinstance(obj, dict):
            for v in obj.values(): scan(v)
        elif isinstance(obj, list):
            for v in obj: scan(v)
    for k, cfg in configs.items():
        if "style" in k.lower() or "palette" in cfg or "canvas" in cfg or "colors" in cfg:
            scan(cfg)
    return pal

def cmd_audit(args: argparse.Namespace) -> int:
    case_path, res_path, cwd = Path(args.input).resolve(), Path(args.output).resolve(), Path.cwd().resolve()
    errors, warnings, passes = [], [], []
    case_obj, c_err = _load_json(case_path)
    if c_err or not isinstance(case_obj, dict):
        print(json.dumps({"status": "fail", "exit_code": 1, "errors": [f"[Check 1] {c_err or 'invalid case.json'}"], "warnings": [], "passes": []}, ensure_ascii=False)); return 1
    res_obj, r_err = _load_json(res_path)
    if r_err or not isinstance(res_obj, dict):
        print(json.dumps({"status": "fail", "exit_code": 1, "errors": [f"[Check 1] result.json invalid or missing: {r_err or 'root not dict'}"], "warnings": [], "passes": []}, ensure_ascii=False)); return 1
    exp_cid, got_cid = str(_find_key(case_obj, ("case_id", "id")) or case_path.stem), res_obj.get("case_id")
    if not got_cid or str(got_cid) != exp_cid: errors.append(f"[Check 1] case_id mismatch: expected {exp_cid!r}, got {got_cid!r}")
    else: passes.append(f"[Check 1] case_id verified: {exp_cid}")
    contract, targets, env = unwrap_output_contract(case_obj.get("output_contract"), case_obj), extract_audit_targets(res_obj, res_path.parent, cwd), probe_env()
    status_val = str(res_obj.get("status") or "").lower()
    honest_partial, no_renderer = status_val in ("partial", "needs_review") and bool(res_obj.get("limits") or res_obj.get("uncertainty")), env["best_renderer"] is None
    _check_series(case_obj, res_obj, targets, honest_partial and no_renderer, errors)
    check_required_files(contract, res_obj, res_path, cwd, honest_partial, no_renderer, errors, warnings)
    errors.extend(targets["errors"])
    originals = {_resolve(path, case_path.parent, cwd).resolve() for _, path, _ in figure_rows(case_obj) if path}
    originals.update(_resolve(path, case_path.parent, cwd).resolve() for _, path in
                     _parse_asset_entries(_find_key(case_obj, ("assets","icons","materials","available_assets"))) if path)
    def writable(path):
        target = path.resolve()
        if target in originals or not target.is_relative_to(res_path.parent) or (target.is_file() and target.stat().st_nlink > 1):
            warnings.append(f"[Check 3] skipped write to protected file: {path}")
            return False
        return True
    if args.inline_assets and case_obj.get("allow_inline_assets", True) is not False:
        fb_dirs = [case_path.parent, case_path.parent / "assets", case_path.parent / "materials", cwd, cwd / "assets"]
        for art in targets["artifacts"]:
            if art["ext"] == ".svg" and art["path"].is_file() and writable(art["path"]):
                inline_svg_assets(art["path"], fallback_dirs=fb_dirs)
    if args.render and env["best_renderer"]:
        for fi in targets["figure_items"]:
            if fi["svg"] and fi["svg"].exists():
                dst = fi["png"] or (fi["svg"].with_suffix(".png") if contract["expects_png_preview"] else None)
                if dst and writable(dst) and (not dst.exists() or dst.stat().st_mtime < fi["svg"].stat().st_mtime):
                    ok, msg = render_svg_to_png(fi["svg"], dst, env["best_renderer"])
                    target = passes if ok else warnings if honest_partial else errors
                    target.append(f"[Stage B] render {fi['id']}: {msg}")
    for rf in contract["required_fields"]:
        val = res_obj.get(rf)
        if rf not in res_obj or val is None or val == "":
            (warnings if (honest_partial and no_renderer and "png" in rf.lower()) else errors).append(
                f"[Check 15] PNG-related field {rf!r} exempted under honest {status_val}" if (honest_partial and no_renderer and "png" in rf.lower()) else f"[Check 2] missing or null required field: {rf}")
        elif rf in contract["field_types"] and not _type_matches(val, contract["field_types"][rf]):
            errors.append(f"[Check 2] type mismatch for {rf}: expected {contract['field_types'][rf]}")
    valid_pngs, png_probes = [], {}
    for art in targets["artifacts"]:
        p = art["path"]
        if not p.exists() or p.stat().st_size == 0:
            (warnings if (art["ext"] == ".png" and honest_partial and no_renderer) else errors).append(
                f"[Check 15] missing PNG {art['raw']} exempted (no renderer, status={status_val})" if (art["ext"] == ".png" and honest_partial and no_renderer) else f"[Check 3] declared artifact missing or empty: {art['raw']} ({art['field_path']})")
        elif art["ext"] == ".png":
            if not read_png_dimensions(p): errors.append(f"[Check 4] invalid PNG magic or IHDR: {art['raw']}")
            else:
                pp = probe_png(p); png_probes[p] = pp
                if pp.get("probe_status") == "ok" and pp.get("blank_or_corrupt"): errors.append(f"[Check 4] rendered PNG appears blank/monochrome: {art['raw']}")
                elif pp.get("probe_status") != "ok" and not pp.get("reason", "").startswith("unsupported PNG mode"):
                    errors.append(f"[Check 4] corrupt PNG {art['raw']}: {pp.get('reason')}")
                else:
                    if pp.get("probe_status") != "ok":
                        warnings.append(f"[Check 4] PNG pixel check unavailable: {art['raw']}")
                    valid_pngs.append(p)
    svg_probes: dict[str, dict] = {}
    for fi in targets["figure_items"]:
        sp = fi["svg"]
        if not sp:
            if fi["png"] and fi["png"] in valid_pngs: warnings.append(f"[Check 15] {fi['id']} delivered PNG-only; SVG checks exempted")
            continue
        if not sp.exists() or sp.stat().st_size == 0: continue
        pr = probe_svg(sp); svg_probes[fi["id"]] = pr
        if not pr["valid"]: errors.append(f"[Check 5] invalid SVG ({fi['id']}): {pr.get('error') or 'missing <svg> or canvas'}"); continue
        if pr["duplicate_ids"]: errors.append(f"[Check 6] duplicate id in {fi['id']}: {', '.join(pr['duplicate_ids'][:5])}")
        if pr["dangling_refs"]: errors.append(f"[Check 7] dangling #ref in {fi['id']}: {', '.join(pr['dangling_refs'][:5])}")
        for iref in pr["image_refs"]:
            if not iref.startswith("data:") and "://" not in iref and (not (sp.parent / iref).resolve().exists() or (sp.parent / iref).resolve().stat().st_size == 0):
                errors.append(f"[Check 8] broken <image> link in {fi['id']}: {iref}")
        if pr["risky_classes"] or pr["duplicate_css_classes"]: warnings.append(f"[Check 13] {fi['id']} risky/duplicate CSS classes: {pr['risky_classes'] or pr['duplicate_css_classes']}")
        if pr["image_refs"] and not pr["text_list"]: warnings.append(f"[Check 15] {fi['id']} wraps raster <image> without editable <text> overlay")
        for gi in pr.get("geometry_issues") or []: warnings.append(f"[Check 17] {fi['id']} geometry: {gi}")
        if fi["png"] and fi["png"] in png_probes and (pp := png_probes[fi["png"]]).get("aspect_ratio") and pr.get("viewBox"):
            try:
                vb_p = [float(x) for x in re.split(r"[\s,]+", pr["viewBox"].strip())]; svg_ar = vb_p[2] / vb_p[3]
                if abs(pp["aspect_ratio"] - svg_ar) / max(0.01, svg_ar) > 0.15: warnings.append(f"[Check 17] {fi['id']} PNG/SVG aspect ratio mismatch ({pp['aspect_ratio']} vs {svg_ar:.3f})")
            except (ValueError, IndexError, ZeroDivisionError):
                warnings.append(f"[Check 17] invalid viewBox in {fi['id']}")
    pt, exp_counts, asset_reqs = _merge_fig_constraints(case_obj)
    check_texts(pt, svg_probes, errors)
    missing_assets = {aid for aid, ps in _parse_asset_entries(_find_key(case_obj, ("assets", "materials", "icons", "available_assets"))) if ps and not _resolve(ps, case_path.parent, cwd).exists()}
    check_stages(case_obj, svg_probes, targets["configs"], missing_assets if honest_partial else set(), errors, warnings, res_path.parent)
    if isinstance(exp_counts, dict):
        for fid, exp_n in exp_counts.items():
            if fid in svg_probes and svg_probes[fid]["node_id_counts"] and isinstance(exp_n, int) and sum(svg_probes[fid]["node_id_counts"].values()) != exp_n:
                errors.append(f"[Check 10] node count mismatch in {fid}: expected {exp_n}, got {sum(svg_probes[fid]['node_id_counts'].values())}")
    if isinstance(asset_reqs, dict):
        for fid, reqs in asset_reqs.items():
            if fid in svg_probes and isinstance(reqs, dict):
                pr = svg_probes[fid]; ac = pr["asset_id_counts"]
                for aid, exp_c in reqs.items():
                    if ac: got_c = ac.get(aid, 0)
                    else: got_c = pr.get("drawn_ids",{}).get(aid, 0) or sum(Path(r).stem == aid for r in pr["image_refs"] if not r.startswith("data:"))
                    if got_c != exp_c:
                        (warnings if (honest_partial and aid in missing_assets) else errors).append(
                            f"[Check 15] missing input asset {aid} exempted in {fid}" if (honest_partial and aid in missing_assets) else f"[Check 10] asset {aid} count mismatch in {fid}: expected {exp_c}, got {got_c}")
    if isinstance(mcolors := _find_key(case_obj, ("mandatory_colors",)), list) and mcolors and svg_probes:
        eff = {c for pr in svg_probes.values() for c in pr["effective_colors"]}
        for mc in mcolors:
            if (hx := norm_hex(str(mc))) and hx not in eff: errors.append(f"[Check 11] mandatory color {hx} has 0 hits in SVG series")
    palette, prim_fonts, bgs, vbs, msets = _collect_palette(targets["configs"]), set(), set(), set(), []
    check_role_styles(svg_probes, targets["configs"], errors, warnings)
    for fid, pr in svg_probes.items():
        if palette and (extra := [c for c in pr["host_colors"] if c not in palette]): warnings.append(f"[Check 14] {fid} host colors outside style_config: {', '.join(extra[:6])}")
        if f_src := (pr.get("host_fonts") or pr.get("fonts") or []):
            prim_fonts.add(f_src[0].split(",")[0].strip().strip("\"'").lower())
            if pr["has_cjk_text"] and not any(k in ",".join(f_src).lower() for k in SAFE_CJK_FAMILIES): warnings.append(f"[Check 14] {fid} has CJK text without safe CJK font fallback")
        if pr.get("background_hex"): bgs.add(pr["background_hex"])
        if pr.get("viewBox"): vbs.add(pr["viewBox"].strip())
        if pr.get("marker_ids"): msets.append(set(pr["marker_ids"]))
    if not env["cjk_fonts"] and any(p["has_cjk_text"] for p in svg_probes.values()):
        warnings.append("[Check 16] CJK fonts not confirmed locally; verify rendered glyphs")
    if len(prim_fonts) > 1: warnings.append(f"[Check 14] primary font-family drift across figures: {sorted(prim_fonts)}")
    if len(bgs) > 1: warnings.append(f"[Check 18] background drift across SVG series: {sorted(bgs)}")
    if len(vbs) > 1: warnings.append(f"[Check 18] viewBox drift across SVG series: {sorted(vbs)}")
    if len(msets) > 1 and len(set(frozenset(s) for s in msets)) > 1: warnings.append("[Check 18] marker library drift across SVG series")
    if (base_sc := case_path.parent / "style_config.json").exists() and (bl := _load_json(base_sc)[0]) and isinstance(bl, dict):
        for k, cfg in targets["configs"].items():
            if "style" in k.lower() and (bl.get("fonts") != cfg.get("fonts") or _collect_palette({k: bl}) - _collect_palette({k: cfg})):
                warnings.append(f"[Check 18] incremental style_config drift detected against {base_sc.name}")
    if case_obj.get("expects_png_preview") and not (honest_partial and no_renderer):
        for fi in targets["figure_items"]:
            if fi["svg"] and fi["png"] not in valid_pngs:
                errors.append(f"[Check 12] {fi['id']} needs a valid PNG path in result.json")
    if contract["expects_png_preview"] and not valid_pngs:
        (warnings if (honest_partial and no_renderer) else errors).append("[Check 15] no renderer available; honest partial status accepted" if (honest_partial and no_renderer) else "[Check 12] contract expects PNG preview but no valid PNG was produced")
    if status_val == "success" and errors: errors.append("[Check 12] status=='success' reported despite audit errors")
    exit_code = 1 if errors else 0
    s_mat = {"backgrounds": sorted(bgs), "viewboxes": sorted(vbs), "primary_fonts": sorted(prim_fonts)}
    print(json.dumps({"status": "fail" if errors else "pass", "exit_code": exit_code, "errors": errors, "warnings": warnings, "passes": passes, "series_matrix": s_mat}, ensure_ascii=False, indent=2))
    return exit_code


def main() -> int:
    ap = argparse.ArgumentParser(prog="fig_kit.py", description="Scientific figure series inspect & audit CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_in = sub.add_parser("inspect"); p_in.add_argument("--input", required=True); p_in.add_argument("--task"); p_in.add_argument("--workdir")
    p_in.add_argument("--brief", action="store_true", help="omit large probe details and excerpts")
    p_in.add_argument("--emit-image-requests", help="optional path to write new_figure_plan JSON")
    p_au = sub.add_parser("audit"); p_au.add_argument("--input", required=True); p_au.add_argument("--output", required=True); p_au.add_argument("--render", action="store_true"); p_au.add_argument("--inline-assets", action="store_true")
    ns = ap.parse_args(); return cmd_inspect(ns) if ns.cmd == "inspect" else cmd_audit(ns)
if __name__ == "__main__": sys.exit(main())
