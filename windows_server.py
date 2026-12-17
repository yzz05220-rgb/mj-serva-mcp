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
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("mj-serva-windows")
cfg = base.get_config()
cfg.state_dir.mkdir(parents=True, exist_ok=True)
config = Path(os.environ.get("MJ_CONFIG_FILE", base.ROOT / "config.json"))
defaults = (json.loads(config.read_text(encoding="utf8")) if config.is_file() else {}).get(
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
                owner=cfg.owner, defaults=defaults, **params)
    script = "const cfg=" + json.dumps(data) + ";\n" + (base.ROOT / "ego.mjs").read_text(encoding="utf8")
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
def status() -> dict[str, object]:
    """Verify sole owner and private folder, show active defaults and pending requests."""
    state = browser("status")
    return dict(folder=cfg.folder_name, owner=cfg.owner, private=True,
                visible_jobs=list(state.pop("jobs")), **state,
                pending=[r["request"] for r in records() if r["status"] == "pending"])


@mcp.tool()
@locked
def imagine(text: str, request_id: str, aspect: str = "4:5", submit: bool = False) -> dict[str, object]:
    """Preflight one Midjourney image prompt using configured defaults. Set submit=true only for an authorized Relax job. Reuse request_id on retries. Then poll."""
    path = base.ledger(request_id)
    parsed = base.parse_prompt(text, aspect)
    digest = hashlib.sha256(parsed["line"].encode()).hexdigest()
    if path.exists():
        _, rec = base._read_ledger(request_id)
        if rec["digest"] != digest:
            raise ValueError("Request ID already used for different prompt")
        return dict(base.summary(rec), duplicate=True, submitted=False)
    if submit and any(r["status"] == "pending" for r in records()):
        raise ValueError("Poll pending request first")
    rec = dict(request=request_id, digest=digest, status="pending",
               prefix=parsed["body"][:72], aspect=parsed["aspect"], created=time.time())
    used = parsed["used"]
    result = browser("imagine", line=parsed["line"], aspect=parsed["aspect"],
                     submit=submit, record=rec, ledger=str(path),
                     style=bool({"sref","profile"} & used),
                     personal=bool({"profile","stylize"} & used))
    return dict(result, request_id=request_id)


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
            rec.update(status="complete", job=matches[0])
            write_record(path, rec)
            break
        if time.monotonic() >= end:
            break
        time.sleep(3)
    result = base.summary(rec)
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
