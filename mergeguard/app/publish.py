"""What the MergeGuard check run says (build step 6d, decision D-019).

    title    "Run 2 of 40 test files · risk medium (34)" or "Run the full suite: <reason> · risk ..."
    summary  why, the risk reasons in plain words, and that MergeGuard never blocks a merge
    text     the selected files, then one fenced block for machines (ci/mergeguard_ci.py reads it):

        ```mergeguard-json
        {"version": 1, "head_sha": ..., "mode": "select" | "full", "files": [...], "reason": ..., "risk": ...}
        ```

A stale analysis is published as "full": the CI run of an old head must never wait or skip.
A selection too large to publish becomes "full" too. No LLM writes any of this (D-018).
"""

from __future__ import annotations

import json

from mergeguard.app.analysis import Decision

MAX_OUTPUT = 65535
MAX_TITLE = 255
MAX_REASON = 500
FENCE = "mergeguard-json"


def payload(d: Decision) -> dict:
    mode = "select" if d.mode == "select" else "full"
    reason = "superseded by a newer push" if d.mode == "stale" else d.reason[:MAX_REASON]
    risk = None if d.risk is None else {"score": d.risk.score, "band": d.risk.band,
                                        "reasons": [[name, pts] for name, pts in d.risk.reasons]}
    return {"version": 1, "head_sha": d.head_sha, "mode": mode, "files": list(d.files) if mode == "select" else [],
            "reason": reason, "risk": risk}


def _title(p: dict, test_files: int) -> str:
    risk = "" if p["risk"] is None else f" · risk {p['risk']['band']} ({p['risk']['score']})"
    head = (f"Run {len(p['files'])} of {test_files} test files" if p["mode"] == "select"
            else f"Run the full suite: {p['reason']}")
    title = head + risk
    return title if len(title) <= MAX_TITLE else title[: MAX_TITLE - 1] + "…"


def _summary(p: dict) -> str:
    lines = [f"**Why:** {p['reason']}", ""]
    if p["risk"] is not None:
        lines += [f"**Risk {p['risk']['band']} ({p['risk']['score']}/100)**, a label only: it does not change "
                  "which tests run.", ""]
        lines += [f"- {name}: +{pts}" for name, pts in p["risk"]["reasons"]]
        lines.append("")
    lines.append("MergeGuard never blocks a merge. When it is unsure, it runs the full suite.")
    return "\n".join(lines)


def _text(p: dict) -> str:
    listed = (["Selected test files:", *[f"- `{f}`" for f in p["files"]], ""] if p["mode"] == "select"
              else ["Every test runs.", ""])
    return "\n".join(listed + [f"```{FENCE}", json.dumps(p, sort_keys=True), "```", ""])


def render(d: Decision) -> dict[str, str]:
    p = payload(d)
    out = {"title": _title(p, d.test_files), "summary": _summary(p), "text": _text(p)}
    if max(len(v) for v in out.values()) > MAX_OUTPUT:
        return render(Decision(d.head_sha, "full", (), "selection too large to publish", d.risk, d.test_files,
                               d.blobs_fetched))
    return out
