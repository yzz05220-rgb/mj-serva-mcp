"""Windows stdio MCP using the interactive Ego session."""
import functools
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import shutil
import subprocess
import time

import server as base
import recipe
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("mj-serva-windows")
cfg = base.get_config()
cfg.state_dir.mkdir(parents=True, exist_ok=True)
config = Path(os.environ.get("MJ_CONFIG_FILE", base.ROOT / "config.json"))
settings = json.loads(config.read_text(encoding="utf8")) if config.is_file() else {}
defaults = settings.get(
    "windows_defaults", ["Styles", "Personalization"])
ego = os.environ.get("MJ_EGO") or shutil.which("ego-browser")


def locked(fn):
    @functools.wraps(fn)
    def call(*args, **kwargs):
        with (cfg.state_dir / "session.lock").open("a+b") as f:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return fn(*args, **kwargs)
    return call


def browser(mode, **params):
    data = dict(mode=mode, url=cfg.folder_url, name=cfg.folder_name,
                owner=cfg.owner, defaults=defaults, person=settings.get("windows_personal", {}), **params)
    script = "const cfg=" + json.dumps(data) + ";\n" + "\n".join(
        (base.ROOT / filename).read_text(encoding="utf8") for filename in ("composer.mjs", "ego.mjs"))
    proc = subprocess.run([ego, "nodejs"], input=script, capture_output=True,
                          encoding="utf8", errors="replace", timeout=65,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    for line in (proc.stdout + "\n" + proc.stderr).splitlines():
        if line.startswith("MJ_RESULT=") and not proc.returncode:
            return json.loads(line[10:])
    raise RuntimeError((proc.stderr or proc.stdout)[:600])


def records():
    for path in cfg.state_dir.glob("*.json"):
        yield json.loads(path.read_text(encoding="utf8"))


@mcp.tool()
@locked
def status(inspect_settings: bool = False) -> dict[str, object]:
    """Verify sole owner and private folder, show active defaults and pending requests."""
    state = browser("catalog" if inspect_settings else "status")
    return dict(folder=cfg.folder_name, owner=cfg.owner, private=True,
                personal=settings.get("windows_personal"), default_moodboard=settings.get("windows_board"),
                visible_jobs=list(state.pop("jobs")), **state,
                pending=[r["request"] for r in records() if r["status"] == "pending"])


def run_request(text, request_id, aspect, submit, chinese, personal, moodboard, stylize,
                raw, weights, sources=None, region=None, reframe="", upload=False):
    path = base.ledger(request_id)
    editing = sources is not None
    refs = recipe.references(sources) if editing else []
    recipe.geometry(region, reframe)
    plan = recipe.prepare(text, aspect, personal=personal, moodboard=moodboard, stylize=stylize,
                          raw=raw, weights=weights, settings=settings, editing=editing)
    plan.update(sources=refs, region=region, reframe=reframe, mode="edit" if editing else "imagine")
    key = recipe.digest(plan)
    if path.exists():
        _, rec = base._read_ledger(request_id)
        legacy = not editing and not rec.get("plan") and rec["digest"] == hashlib.sha256(
            base.parse_prompt(text, aspect)["line"].encode()).hexdigest()
        if not legacy and rec["digest"] != key:
            raise ValueError("Request ID already used for different prompt, sources or settings")
        return dict(base.summary(rec), duplicate=True, submitted=False)
    if submit and any(r["status"] == "pending" for r in records()):
        raise ValueError("Poll pending request first")
    if submit and not chinese.strip():
        raise ValueError("Supply the Chinese version for the image record")
    rec = dict(request=request_id, digest=key, status="pending", plan=plan, chinese=chinese,
               prefix=plan["body"][:72], aspect=plan["aspect"], created=time.time())
    extra = {}
    if region or reframe:
        if len(refs) != 1 or "job" not in refs[0]:
            raise ValueError("Select/Reframe needs one visible folder job")
        extra = refs[0]
    result = browser("region" if extra else plan["mode"], plan=plan, submit=submit,
                     record=rec, ledger=str(path), upload=upload, **extra)
    return dict(result, request_id=request_id, plan=plan, summary=describe(plan, result))


@mcp.tool()
@locked
def imagine(text: str, request_id: str, aspect: str = "4:5", submit: bool = False,
            chinese: str = "", personal: bool = False, moodboard: str = "",
            stylize: int | None = None, raw: bool = True,
            weights: list[float] | None = None) -> dict[str, object]:
    """Plan for this image, not the last image. English text, Chinese version, aspect, stylize 0..1000.
    personal=true uses ONLY the pinned profile. moodboard: empty=off, 'default'=board 1, or named board.
    Optional weights [profile, board] require verification. Only submit authorized Relax requests.
    Preflight by default. Use edit for actual changes to a source. Reuse the request_id when retrying."""
    return run_request(text, request_id, aspect, submit, chinese, personal, moodboard,
                       stylize, raw, weights)


@mcp.tool()
@locked
def edit(text: str, request_id: str, sources: list[str], aspect: str,
         chinese: str = "", submit: bool = False, personal: bool = False, moodboard: str = "",
         stylize: int | None = None, raw: bool = True, weights: list[float] | None = None,
         region: list[float] | None = None, reframe: str = "", upload: bool = False) -> dict[str, object]:
    """Edit 1..4 images in order. Use folder UUID#1..4 or authorized absolute local files.
    Use source aspect unless requested otherwise. Text specifies change and preservation, chinese is its translation.
    submit=true sends one verified Relax edit. Local files require upload=true for dry runs.
    region=[left,top,width,height] in 0..1 or reframe ratio use native editor preview only (no verified Relax).
    Never substitute a generation for a blocked edit."""
    return run_request(text, request_id, aspect, submit, chinese, personal, moodboard,
                       stylize, raw, weights, sources, region, reframe, upload)


def describe(plan, check):
    mode = "编辑" if plan["sources"] else "生图"
    readings = check.get("observed", {})
    percent = readings.get("stylize_percent")
    value = str(plan["stylize"]) + (f"（{percent}）" if percent else "")
    parts = [mode, plan.get("reframe") or plan["aspect"],
             plan["profile"] or "个人关", plan["board"] or "情绪板关", "风格化 " + value]
    if plan["requested_mix"]:
        parts.append("请求配比 " + " / ".join(f"{v:g}%" for v in plan["requested_mix"]))
    parts.append("Relax" if "Relax" in readings.get("selected", []) else "速度未核实")
    return " · ".join(parts)


def save_recipe(rec):
    """Persist actual card parameters separately from what was requested and confirmed before send."""
    if "plan" not in rec:
        return {}
    folder = cfg.output_dir / rec["job"]
    folder.mkdir(exist_ok=True, parents=True)
    params = rec.get("actual", [])
    plan = rec["plan"]
    codes = [item.split()[1:] for item in params if item.startswith(("--p ", "--profile "))]
    actual_codes = [v.split("::")[0] for group in codes for v in group]
    mismatches = []
    for code in plan["codes"]:
        if code not in actual_codes:
            mismatches.append("Profile/board code not confirmed on result: " + code)
    if plan["board"] in ("", settings.get("windows_board", {}).get("name")):
        if set(actual_codes) - set(plan["codes"]):
            mismatches.append("Unexpected profile or moodboard code")
    if plan["raw"] != ("--raw" in params):
        mismatches.append("Raw setting not confirmed on result")
    if not params:
        mismatches.append("No parameters visible on the result card")
    for item in params:
        if item.startswith(("--stylize ", "--s ")) and item.split()[1] != str(plan["stylize"]):
            mismatches.append("Stylize mismatch")
        if item.startswith("--ar ") and item.split()[1] != plan["aspect"]:
            mismatches.append("Aspect mismatch")
        if item.startswith(("--fast", "--turbo")):
            mismatches.append("Speed mismatch")
    summary = describe(plan, rec["checked"])
    record = dict(request=rec["request"], job=rec["job"], chinese=rec["chinese"],
                  summary=summary,
                  requested=plan, before_send=rec["checked"], actual_parameters=params,
                  result_codes=actual_codes, discrepancies=mismatches)
    target = folder / "parameters.json"
    target.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf8")
    return dict(parameters=str(target), summary=summary, actual=params, discrepancies=mismatches)



def image(job, i):
    out = cfg.output_dir / job / f"{i+1:02}.png"
    if out.exists():
        if cached := base.pnginfo(out):
            return cached
        raise ValueError("Refusing to overwrite invalid image")
    pattern = base._download_name_re(cfg.owner, job, i)
    def snapshot():
        return base._snapshot_matching_downloads(cfg, job, i, pattern)
    old = snapshot()
    browser("download", job=job, index=i)
    for _ in range(100):
        for src, stamp in snapshot().items():
            if old.get(src) != stamp and (info := base.pnginfo(src)):
                out.parent.mkdir(parents=True, exist_ok=True)
                with src.open("rb") as inp, out.open("xb") as dst:
                    shutil.copyfileobj(inp, dst)
                saved = base.pnginfo(out)
                if not saved or saved["sha256"] != info["sha256"]:
                    raise ValueError("PNG copy failed")
                return saved
        time.sleep(.5)
    raise TimeoutError("No matching PNG. Check Ego multiple download permission for www.midjourney.com and Downloads folder.")


def save_images(job, index):
    if not base.UUID_RE.fullmatch(job) or index not in range(5):
        raise ValueError("Expected job UUID and index 0..4")
    if not any(r.get("job") == job and r["status"] == "complete" for r in records()):
        raise ValueError("Unknown job")
    return [image(job, i) for i in (range(4) if index == 0 else [index-1])]


@mcp.tool()
@locked
def download(job: str, index: int = 0) -> dict[str, object]:
    """Save verified PNG originals for a completed job. 0 selects all, 1..4 selects one."""
    return {"files": save_images(job, index)}


@mcp.tool()
@locked
def poll(request_id: str, wait_seconds: int = 0, save: bool = False) -> dict[str, object]:
    """Check one submitted request, optionally wait up to 45s and save all four originals."""
    path, rec = base._read_ledger(request_id)
    end = time.monotonic() + min(45, max(0, wait_seconds))
    while rec["status"] == "pending":
        jobs = browser("status")["jobs"]
        matches = [key for key, card in jobs.items() if key not in rec["previous"]
                   and base.norm_prefix(card["prefix"]).startswith(base.norm_prefix(rec["prefix"]))]
        if len(matches) > 1:
            raise ValueError("Ambiguous matching jobs")
        if matches and set(jobs[matches[0]]["images"]) == set(range(4)):
            rec.update(status="complete", job=matches[0], actual=jobs[matches[0]].get("parameters", []))
            write_record(path, rec)
            break
        if time.monotonic() >= end:
            break
        time.sleep(3)
    result = base.summary(rec)
    if rec["status"] == "complete":
        result.update(save_recipe(rec))
    if save and rec["status"] == "complete":
        result["files"] = save_images(rec["job"], 0)
    return result


def write_record(path, rec):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec), encoding="utf8")
    tmp.replace(path)


@mcp.tool()
@locked
def release_pending(request_id: str, confirm_not_submitted: bool = False) -> dict[str, object]:
    """Release a pending request only after manual confirmation that it never submitted."""
    path, rec = base._read_ledger(request_id)
    if not confirm_not_submitted or rec["status"] != "pending":
        raise ValueError("Requires confirmed unsubmitted pending request")
    rec["status"] = "released"
    write_record(path, rec)
    return base.summary(rec)


if __name__ == "__main__":
    mcp.run()
