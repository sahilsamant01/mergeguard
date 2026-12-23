"""Build docs/demo/demo.gif from the real screenshots in docs/demo and the real CI log lines.

    python3 scripts/make_demo_gif.py      # needs Pillow (not a project dependency)
"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent; SCR = ROOT / "docs/demo"; OUT = SCR / "demo.gif"
W, H = 960, 760
BG, INK, DIM, ACC, OK, CAP = (13, 17, 23), (230, 237, 243), (139, 148, 158), (88, 166, 255), (63, 185, 80), (31, 111, 235)
sans = lambda s: ImageFont.truetype("/System/Library/Fonts/HelveticaNeue.ttc", s)
mono = lambda s: ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", s)

def card(lines):
    im = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(im); y = 0
    total = sum(f.size + gap for _, f, _, gap in lines); y = (H - total) // 2
    for text, font, color, gap in lines:
        w = d.textlength(text, font=font); d.text(((W - w) / 2, y), text, font=font, fill=color); y += font.size + gap
    return im

def shot(path, caption, sub):
    im = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 96], fill=CAP)
    d.text((28, 18), caption, font=sans(30), fill=(255, 255, 255)); d.text((28, 58), sub, font=sans(20), fill=(220, 230, 255))
    s = Image.open(path).convert("RGB"); s = s.resize((W, round(s.height * W / s.width)))
    im.paste(s.crop((0, 0, W, H - 96)), (0, 96)); return im

def log(title, pr_line, lines, note):
    im = Image.new("RGB", (W, H), BG); d = ImageDraw.Draw(im)
    box = 70 + 44 * len(lines); top = (H - (100 + box + 70)) // 2
    d.text((40, top), title, font=sans(30), fill=INK); d.text((40, top + 44), pr_line, font=sans(20), fill=DIM)
    d.rounded_rectangle([30, top + 100, W - 30, top + 100 + box], radius=10, fill=(1, 4, 9), outline=(48, 54, 61))
    y = top + 135
    for text, color in lines:
        d.text((56, y), text, font=mono(19), fill=color); y += 44
    d.text((40, top + 100 + box + 36), note, font=sans(20), fill=DIM); return im

frames = [
    (card([("MergeGuard", sans(64), INK, 28), ("A GitHub App that picks the tests a pull request needs,", sans(26), DIM, 12),
           ("and runs everything when it is unsure.", sans(26), DIM, 40), ("Live on sahilsamant01/mergeguard-demo", sans(22), ACC, 0)]), 2800),
    (shot(ROOT / "docs/demo/1-check-run-selects-one-file.jpg", "PR #1 changes one module", "MergeGuard's check run: run 1 of 8 test files"), 3600),
    (log("The CI step runs just that", "PR #1, from the tests job log", [
        ("MergeGuard: running 1 selected test file (selected)", OK), ("1 passed in 0.01s", INK)],
        "Real log lines, 2026-12-22. Decided 13 s after the webhook."), 3000),
    (shot(ROOT / "docs/demo/2-check-run-hub-full-suite.jpg", "PR #2 changes a module everything imports", "Too central to guess: run the full suite, and say why"), 3200),
    (shot(SCR / "3-check-run-config-full-suite.jpg", "PR #3 changes pyproject.toml", "A config file it can't map: run the full suite"), 3000),
    (shot(SCR / "5-server-off-no-check-run.jpg", "PR #5: MergeGuard's server switched off", "No MergeGuard check run arrives"), 3000),
    (log("CI waits 3 minutes, then runs everything", "PR #5, from the tests job log", [
        ("17:33:59  Run python ci/mergeguard_ci.py -q", DIM),
        ("17:37:03  MergeGuard: running the full suite:", OK), ("          no MergeGuard result in time", OK),
        ("17:37:04  9 passed in 0.02s", INK)],
        "Never skips tests silently. Never blocks a merge."), 4000),
    (card([("On sympy's held-out pull requests", sans(28), DIM, 22), ("66.9% of test time saved", sans(48), INK, 14),
           ("4 of 4 failures caught", sans(48), OK, 26), ("Only 4 failures: recall is shown above about 47%, not 99%,", sans(22), DIM, 8),
           ("so the full suite stays the default whenever in doubt.", sans(22), DIM, 34),
           ("github.com/sahilsamant01/mergeguard", sans(24), ACC, 0)]), 4200),
]
ims = [f.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for f, _ in frames]
ims[0].save(OUT, save_all=True, append_images=ims[1:], duration=[d for _, d in frames], loop=0, optimize=True)
print(OUT, OUT.stat().st_size // 1024, "KB,", len(ims), "frames,", sum(d for _, d in frames) / 1000, "s")
