"""Per-image choices. The website's resting state is never a generation preset."""
import hashlib
import json
import math
from pathlib import Path
import re

import server as base


def prepare(text, aspect, *, personal, moodboard, stylize, raw, weights, settings, editing):
    # Handle --no separately: only a single trailing list, not more command flags.
    body, *negative = re.split(r"\s+--no\s+", text)
    if len(negative) > 1 or negative and (
        not re.fullmatch(r"[\w ,.'’\-]{1,300}", negative[0]) or "--" in negative[0]
    ):
        raise ValueError("Put one plain --no list last")
    parsed = base.parse_prompt(body, aspect)
    line = parsed["line"]
    speed = "Relax" if "relax" in parsed["used"] else settings.get("windows_speed", "Relax")
    if speed not in ("Relax", "Web"):
        raise ValueError("Expected windows_speed Web or Relax")
    person, default = settings.get("windows_personal", {}), settings.get("windows_board", {})
    board = default.get("name") if moodboard == "default" else moodboard.strip()
    if moodboard and (not board or len(board) > 100 or "\n" in board):
        raise ValueError("Invalid moodboard")
    if "profile" in parsed["used"]:
        match = re.search(r" --(?:p|profile) (.+?)(?= --)", line)
        codes = match[1].split()
        if moodboard or weights:
            raise ValueError("Use structured choices or --p, not both")
        chosen = [code.split("::")[0] for code in codes]
        allowed = [person.get("code"), default.get("code")]
        if len(set(chosen)) != len(chosen) or any(code not in allowed for code in chosen):
            raise ValueError("Only the pinned profile and known default board can use raw codes")
        board = default["name"] if allowed[1] in chosen else ""
        if any("::" in code for code in codes):
            if len(codes) != 2:
                raise ValueError("Relative weights require two references")
            by_code = {v.split("::")[0]:float(v.partition("::")[2] or 1) for v in codes}
            weights = [by_code[k] for k in allowed]
        line = line[:match.start()] + line[match.end():]
    # The legacy personal switch cannot override the owner's required profile.
    if not (person.get("name") and re.fullmatch(r"[A-Za-z0-9]+", person.get("code") or "")):
        raise ValueError("Configure a pinned personal profile first")
    if weights is not None:
        if not board or board != default.get("name") or len(weights) != 2 or not all(
            math.isfinite(x) and 0.1 <= x <= 10 for x in weights
        ):
            raise ValueError("Use two relative weights within 0.1..10 for the pinned profile and default moodboard")
    if stylize is not None:
        if "stylize" in parsed["used"] or not 0 <= stylize <= 1000:
            raise ValueError("Use one stylize value within 0..1000")
        line += f" --s {stylize}"
    elif "stylize" in parsed["used"]:
        stylize = int(re.search(r" --(?:s|stylize) (\d+)", line)[1])
    else:
        stylize = 100
        line += " --s 100"
    if not raw:
        if "raw" in parsed["used"]:
            raise ValueError("Raw conflicts with raw=false")
        line = line.replace(" --raw ", " ")
    if speed == "Web":
        line = line.replace(" --relax", "")
    if "sref" in parsed["used"] and board:
        raise ValueError("Use a style reference or moodboard separately so its selection can be verified")
    if editing and ("sref" in parsed["used"] or "v" in parsed["used"]):
        raise ValueError("Let the edit model choose its version and use edit references")
    if negative:
        line += " --no " + negative[0]
    codes = [person["code"]]
    if board and board == default.get("name") and default.get("code"):
        codes.append(default["code"])
    if codes:
        line += " --p " + " ".join(f"{c}::{weights[i]:g}" if weights else c
                                 for i, c in enumerate(codes))
    if len(line) > 2000:
        raise ValueError("Prompt with parameters is too long")
    version = re.search(r" --v ([\d.]+)", line)
    return dict(line=line, body=parsed["body"], aspect=parsed["aspect"], raw=raw,
                version=version[1] if version else None, speed=speed,
                stylize=stylize, profile=person["name"], board=board,
                codes=codes, weights=weights, style_reference="sref" in parsed["used"],
                requested_mix=[round(v * 100 / sum(weights), 2) for v in weights] if weights else None)


def references(sources):
    if not 1 <= len(sources) <= 4:
        raise ValueError("Attach one to four images")
    result = []
    for source in sources:
        match = re.fullmatch(r"([0-9a-f-]{36})#([1-4])", source)
        if match and base.UUID_RE.fullmatch(match[1]):
            result.append(dict(job=match[1], index=int(match[2])-1))
        else:
            p = Path(source)
            if not p.is_absolute() or not p.is_file() or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                raise ValueError("Use a visible private-folder job UUID#1..4 or an authorized absolute image path")
            result.append(dict(file=str(p), sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    return result


def digest(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def geometry(region, reframe):
    if region is not None:
        if reframe or len(region) != 4 or not all(math.isfinite(x) and 0 <= x <= 1 for x in region):
            raise ValueError("Supply one normalized selection rectangle or a reframe ratio")
        x, y, w, h = region
        if w <= 0 or h <= 0 or x + w > 1 or y + h > 1:
            raise ValueError("Selection outside image")
    if reframe and reframe not in ("16:9", "3:2", "4:3", "1:1", "3:4", "2:3", "9:16"):
        raise ValueError("Unsupported Reframe preset")
