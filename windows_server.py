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
import sys
from pydantic import BaseModel, ConfigDict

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
# Windows SSH may reject a traverse of the active_version_dir junction (WinError 448).
version = Path.home()/".local/share/ego/lite_running_version"
ego = os.environ.get("MJ_EGO") or (
    str(Path(version.read_text(encoding="utf-8-sig").strip()) / "ego-browser.exe")
    if version.is_file() else shutil.which("ego-browser") or "ego-browser.exe")
queue = cfg.state_dir / "queue"
task_name = "MJ-Serva-Desktop"


def locked(fn):
    @functools.wraps(fn)
    def call(*args, **kwargs):
        with (cfg.state_dir / "session.lock").open("a+b") as f:
            deadline = time.monotonic() + (0 if "--worker" in sys.argv else 55)
            while True:
                f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("MJ desktop busy. Check the same request ID.")
                    time.sleep(.25)
            return fn(*args, **kwargs)
    return call


def wake():
    (cfg.state_dir / "worker.error").unlink(missing_ok=True)
    subprocess.run(["schtasks.exe", "/Run", "/TN", task_name], check=True,
                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)


def browser(mode, **params):
    data = dict(mode=mode, url=cfg.folder_url, name=cfg.folder_name,
                owner=cfg.owner, defaults=defaults, person=settings.get("windows_personal", {}), **params)
    files = ("finish.mjs",) if mode == "finish" else ("composer.mjs", "ego.mjs")
    script = "const cfg=" + json.dumps(data) + ";\n" + "\n".join(
        (base.ROOT / filename).read_text(encoding="utf8") for filename in files)
    proc = subprocess.run([ego, "nodejs"], input=script, capture_output=True,
                          encoding="utf8", errors="replace", timeout=65,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    for line in (proc.stdout + "\n" + proc.stderr).splitlines():
        if line.startswith("MJ_RESULT=") and not proc.returncode:
            result = json.loads(line[10:])
            if mode != "finish":
                try:
                    (cfg.state_dir / "last-use").touch()
                    if "--worker" not in sys.argv and not any(queue.glob("*.json")):
                        wake()
                except (OSError, subprocess.CalledProcessError) as exc:
                    # A successful submission must never be retried because cleanup failed.
                    result["cleanup_warning"] = str(exc)
            return result
    raise RuntimeError((proc.stderr or proc.stdout)[:600])


def records():
    for path in cfg.state_dir.glob("*.json"):
        yield json.loads(path.read_text(encoding="utf8"))


@mcp.tool()
@locked
def status(inspect_settings: bool = False) -> dict[str, object]:
    """Verify sole owner and private folder, show active defaults and pending requests."""
    state = browser("catalog" if inspect_settings else "status")
    for r in records():
        if r["status"] == "pending":
            reconcile(r, state)
    state.pop("rejected", None)
    return dict(folder=cfg.folder_name, owner=cfg.owner, private=True,
                speed_policy=settings.get("windows_speed", "Relax"), default_runs=2, personal_required=True,
                personal=settings.get("windows_personal"), default_moodboard=settings.get("windows_board"),
                visible_jobs=list(state.pop("jobs")), **state,
                queued=[p.stem for p in queue.glob("*.json") if not base.ledger(p.stem).exists()],
                rejected=[r["request"] for r in records() if r["status"] == "rejected"],
                pending=[r["request"] for r in records() if r["status"] == "pending"])


def run_request(text, request_id, aspect, submit, chinese, personal, moodboard, stylize,
                raw, weights, sources=None, region=None, reframe="", upload=False,
                prepare_only=False, expected_digest=None):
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
    if expected_digest and expected_digest != key:
        raise ValueError("Image or settings changed after queueing")
    waiting = queue / (request_id + ".json")
    if waiting.exists() and not expected_digest:
        old = json.loads(waiting.read_text(encoding="utf8"))
        if old["digest"] != key:
            raise ValueError("Request ID already queued with different settings")
        return dict(request=request_id, status="queued", duplicate=True, submitted=False)
    if submit and not chinese.strip():
        raise ValueError("Supply the Chinese version for the image record")
    rec = dict(request=request_id, digest=key, status="pending", plan=plan, chinese=chinese,
               prefix=plan["body"][:72], aspect=plan["aspect"], created=time.time())
    if prepare_only:
        return rec
    if submit and any(r["status"] == "pending" and not r.get("job") and
                      r.get("plan", {}).get("body") == plan["body"] for r in records()):
        raise ValueError("Identical prompt still awaiting a job ID. Check original request.")
    extra = {}
    if region or reframe:
        if len(refs) != 1 or "job" not in refs[0]:
            raise ValueError("Select/Reframe needs one visible folder job")
        extra = refs[0]
    result = browser("region" if extra else plan["mode"], plan=plan, submit=submit,
                     record=rec, ledger=str(path), upload=upload, **extra)
    snapshot = result.pop("snapshot", None)
    if snapshot and path.exists():
        _, sent = base._read_ledger(request_id)
        reconcile(sent, snapshot)
        result.update(base.summary(sent))
        if sent["status"] == "rejected":
            result.update(submitted=False, ready=False, problems=["MJ moderation rejected this prompt"])
    return dict(result, request_id=request_id, plan=plan, summary=describe(plan, result))


@mcp.tool()
@locked
def imagine(text: str, request_id: str, aspect: str = "4:5", submit: bool = False,
            chinese: str = "", personal: bool = True, moodboard: str | None = None,
            stylize: int | None = None, raw: bool = True,
            weights: list[float] | None = None) -> dict[str, object]:
    """Plan for this image, not the last image. English text, Chinese version, aspect, stylize 0..1000.
    Mandatory P. Omit moodboard for two runs (default board and no board). Explicit "" or
    "default" requests only one. Paired submissions queue both IDs. Follow verified web speed.
    Preflight by default. Use edit for actual changes to a source. Reuse the request_id when retrying."""
    if moodboard is None:
        item = BatchItem(text=text, request_id=request_id, aspect=aspect, chinese=chinese,
                         personal=personal, stylize=stylize, raw=raw, weights=weights)
        if submit:
            return enqueue([item], True, False)
        checks = [run_request(**part.model_dump(), submit=False) for part in variants(item)]
        return dict(items=checks, ready=all(c.get("ready") for c in checks), submitted=False)
    return run_request(text, request_id, aspect, submit, chinese, personal, moodboard,
                       stylize, raw, weights)


@mcp.tool()
@locked
def edit(text: str, request_id: str, sources: list[str], aspect: str,
         chinese: str = "", submit: bool = False, personal: bool = True, moodboard: str = "",
         stylize: int | None = None, raw: bool = True, weights: list[float] | None = None,
         region: list[float] | None = None, reframe: str = "", upload: bool = False) -> dict[str, object]:
    """Edit 1..4 images in order. Use folder UUID#1..4 or authorized absolute local files.
    Use source aspect unless requested otherwise. Text specifies change and preservation, chinese is its translation.
    submit=true sends one edit with verified speed. Local files require upload=true for dry runs.
    region=[left,top,width,height] in 0..1 or reframe ratio use native editor preview only (no verified Relax).
    The pinned profile is required. Never substitute a generation for a blocked edit."""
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
    parts.append(next((s for s in readings.get("selected", []) if s in ("Fast","Relax")), "速度未核实"))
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
        if item.startswith(("--fast", "--turbo", "--relax")) and (
                item.startswith("--turbo") or item[2:].capitalize() not in rec["checked"].get("observed", {}).get("selected", [])):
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


def reconcile(rec, state):
    if rec["status"] != "pending":
        return
    jobs = state["jobs"]
    body = rec.get("plan", {}).get("body")
    if rec.get("job"):
        matches = [rec["job"]] if rec["job"] in jobs else []
    else:
        claimed = {r.get("job") for r in records() if r["request"] != rec["request"]}
        matches = [key for key, card in jobs.items() if key not in rec["previous"] and key not in claimed
                   and (base.norm_prefix(card["prefix"]) == base.norm_prefix(body) if body else
                        base.norm_prefix(card["prefix"]).startswith(base.norm_prefix(rec["prefix"])))]
    if len(matches) > 1:
        raise ValueError("Ambiguous matching jobs")
    if matches:
        rec["job"] = matches[0]
        card = jobs[rec["job"]]
        if set(card["images"]) == set(range(4)):
            rec.update(status="complete", actual=card.get("parameters", []))
    elif not rec.get("job") and body and state.get("rejected", []).count(body) > rec.get("priorRejections", 0):
        rec.update(status="rejected", reason="MJ moderation")
    else:
        return
    write_record(base.ledger(rec["request"]), rec)


@locked
def refresh(request_id, save):
    if not base.ledger(request_id).exists() and (queue / (request_id + ".json")).exists():
        return dict(request=request_id, status="queued")
    _, rec = base._read_ledger(request_id)
    if rec["status"] == "pending":
        reconcile(rec, browser("status", job=rec.get("job")))
    result = base.summary(rec)
    if rec.get("reason"):
        result["reason"] = rec["reason"]
    if rec["status"] == "complete":
        result.update(save_recipe(rec))
        if save:
            result["files"] = save_images(rec["job"], 0)
    return result


@mcp.tool()
def poll(request_id: str, wait_seconds: int = 0, save: bool = False) -> dict[str, object]:
    """Check one request, optionally wait up to 45s and save all four originals."""
    end = time.monotonic() + min(45, max(0, wait_seconds))
    while True:
        result = refresh(request_id, save)
        if result["status"] not in ("queued", "pending") or time.monotonic() >= end:
            return result
        time.sleep(3)


def write_record(path, rec):
    tmp = path.with_name(path.name + ".tmp")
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


class BatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str
    text: str
    chinese: str
    aspect: str = "4:5"
    sources: list[str] | None = None
    personal: bool = True
    moodboard: str | None = None
    stylize: int | None = None
    raw: bool = True
    weights: list[float] | None = None


def variants(item):
    if item.moodboard is not None:
        return [item]
    if item.sources is not None:
        return [item.model_copy(update=dict(moodboard=""))]
    base.ledger(item.request_id)
    if item.weights is not None:
        raise ValueError("Specify one moodboard for relative weights")
    suffix = "-plain"
    second = item.request_id + suffix
    if len(second) > 64:
        second = item.request_id[:45] + "-" + hashlib.sha256(item.request_id.encode()).hexdigest()[:12] + suffix
    return [item.model_copy(update=dict(moodboard="default")),
            item.model_copy(update=dict(request_id=second, moodboard=""))]


@mcp.tool()
@locked
def batch(items: list[BatchItem], submit: bool = False, upload: bool = False) -> dict[str, object]:
    """Default two runs per new prompt (board and plain). Omit moodboard for both.
    Edits default to one. P always required. Check both returned IDs with batch_status.
    Offline validation unless submit=true. Local files need upload=true too."""
    return enqueue(items, submit, upload)


def enqueue(items, submit, upload):
    if not items:
        raise ValueError("Provide at least one item")
    # A Windows clock tick can cover multiple writes. Allocate order under session.lock.
    order = time.time_ns()
    if submit:
        for path in queue.glob("*.json"):
            order = max(order, json.loads(path.read_text(encoding="utf8"))["created"] + 1)
    results = []
    for item in items:
        try:
            # Validate both before writing either, including prior IDs and profile choices.
            plans = [(part,run_request(**part.model_dump(), submit=True, prepare_only=True))
                     for part in variants(item)]
            for part, rec in plans:
                if rec.get("duplicate"):
                    results.append(rec)
                    continue
                if submit and not upload and any("file" in src for src in rec["plan"]["sources"]):
                    raise ValueError("Local images require upload=true")
                if submit:
                    queue.mkdir(exist_ok=True)
                    write_record(queue / (part.request_id + ".json"),
                                 dict(args=part.model_dump(), body=rec["plan"]["body"], digest=rec["digest"],
                                      created=order))
                    order += 1
                results.append(dict(request=part.request_id, status="queued" if submit else "validated",
                                    profile=rec["plan"]["profile"], board=rec["plan"]["board"],
                                    speed=rec["plan"]["speed"]))
        except (ValueError, OSError) as exc:
            results.append(dict(request=item.request_id, status="invalid", reason=str(exc)))
    if submit and any(r["status"] == "queued" for r in results):
        wake()
    return dict(items=results, submitted=False)


@mcp.tool()
def batch_status(request_ids: list[str], resume: bool = False) -> dict[str, object]:
    """Read local progress without touching Ego. Resume interrupted queue with resume=true.
    Use poll(save=true) per completed ID to download its four PNGs."""
    rows = []
    for req in request_ids:
        if base.ledger(req).exists():
            _, r = base._read_ledger(req)
            row = base.summary(r)
            if r.get("reason"):
                row["reason"] = r["reason"]
        else:
            row = dict(request=req, status="queued" if (queue / (req + ".json")).exists() else "unknown")
        rows.append(row)
    if resume and any(row["status"] in ("queued", "pending") for row in rows):
        wake()
    error = cfg.state_dir / "worker.error"
    return dict(items=rows, worker_error=error.read_text(encoding="utf8") if error.exists() else None)


@locked
def dispatch_step():
    waiting = []
    active = []
    for path in queue.glob("*.json"):
        if base.ledger(path.stem).exists():
            _, r = base._read_ledger(path.stem)
            if r["status"] == "pending" and time.time() - r["created"] < 1800:
                active.append(r)
            else:
                if r["status"] == "complete":
                    save_recipe(r)
                path.unlink()
        else:
            waiting.append((path, json.loads(path.read_text(encoding="utf8"))))
    if not waiting and not active:
        marker = cfg.state_dir / "last-use"
        if marker.exists():
            if time.time() - marker.stat().st_mtime < 45:
                return True
            marker.unlink()
            if not any(r["status"] == "pending" for r in records()):
                outcome = browser("finish")
                (cfg.state_dir / "last-cleanup").write_text(str(outcome), encoding="utf8")
        return False
    if active:
        # A disconnected folder can stay on Starting even after MJ has finished.
        stale = [r for r in active if not r.get("refreshed") and time.time()-r["created"] > 120]
        if stale:
            for r in stale:
                r["refreshed"] = True
                write_record(base.ledger(r["request"]), r)
        snapshot = browser("status", refresh=bool(stale))
        for r in active:
            try:
                reconcile(r, snapshot)
            except ValueError as exc:
                r["reason"] = str(exc)
                write_record(base.ledger(r["request"]), r)
        pending = [r for r in active if r["status"] == "pending"]
        # Identical instructions on different source photos are common. Wait for
        # the previous card's ID so its result cannot be assigned to another photo.
        unbound = {r["plan"]["body"] for r in pending if not r.get("job")}
        waiting = [(p, item) for p, item in waiting if item.get("body") not in unbound]
        if not waiting or sum(bool(r.get("job")) or time.time()-r["created"] < 120 for r in pending) >= 3:
            # Older cards may no longer be mounted. Rotate lookups across pending jobs.
            missing = [r for r in pending if r.get("job") and r["job"] not in snapshot["jobs"]]
            if missing:
                r = min(missing, key=lambda row: row.get("lookup", 0))
                r["lookup"] = time.time()
                reconcile(r, browser("status", job=r["job"]))
                write_record(base.ledger(r["request"]), r)
            return True
    path, item = min(waiting, key=lambda pair: pair[1]["created"])
    try:
        result = run_request(**item["args"], submit=True, upload=True, expected_digest=item["digest"])
        if not base.ledger(path.stem).exists():
            raise ValueError(", ".join(result.get("problems", [])) or "Not submitted")
    except Exception as exc:
        # A ledger created before the click takes precedence even after a browser timeout.
        if not base.ledger(path.stem).exists():
            if isinstance(exc, subprocess.TimeoutExpired) or any(message in str(exc) for message in (
                "Unexpected page", "Existing draft", "Private folder ownership mismatch",
                "Midjourney control timed out", "Folder changed", "ego lite closed",
                "under user control", "security verification pending", "Missing required personal profile",
                "Fast time unavailable"
            )):
                raise
            write_record(base.ledger(path.stem), dict(request=path.stem, digest=item["digest"],
                         status="failed", reason=str(exc)[:500]))
    return True


def worker():
    idle = 0
    errors = 0
    error = cfg.state_dir / "worker.error"
    while idle < 3:
        try:
            idle = 0 if dispatch_step() else idle + 1
            errors = 0
            error.unlink(missing_ok=True)
        except TimeoutError:
            idle = 0
        except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
            errors += 1
            error.write_text(str(exc)[:500], encoding="utf8")
            if errors >= 6 or "under user control" in str(exc) or "Fast time unavailable" in str(exc):
                return
            time.sleep(12)
        time.sleep(2)


if __name__ == "__main__":
    if "--worker" in sys.argv:
        worker()
    else:
        mcp.run()
