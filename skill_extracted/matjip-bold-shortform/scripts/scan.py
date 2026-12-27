#!/usr/bin/env python3
"""새 가게 영상을 한눈에 보고 안정적인 구간을 찾는다.
사용: python3 scan.py <영상 폴더> [결과 폴더]
결과: 훑어보기_1.png ... (영상별 8장면 + 시각), 안정구간.json (흔들림이 적은 2.5초 구간 순위)"""
import glob
import json
import os
import subprocess
import sys
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from text import BOX

W, H, FPS = 288, 512, 15
folder = sys.argv[1]
out = sys.argv[2] if len(sys.argv) > 2 else "."
os.makedirs(out, exist_ok=True)
files = sorted(f for f in glob.glob(os.path.join(glob.escape(folder), "*")) if f.lower().endswith((".mp4", ".mov", ".m4v")))
if not files:
    sys.exit("영상(mp4, mov)을 찾지 못했습니다: " + folder)
font, rows, table = ImageFont.truetype(BOX, 20), [], {}
for path in files:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-an", "-vf",
                          f"fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase:flags=area,crop={W}:{H},format=rgb24",
                          "-f", "rawvideo", "-"], stdout=subprocess.PIPE).stdout
    fr = np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)
    n, name = len(fr), os.path.basename(path)
    row = Image.new("RGB", (8 * 172, 334), "black")
    d = ImageDraw.Draw(row)
    d.text((6, 2), f"{name}   ({n / FPS:.1f}초)", font=font, fill="white")
    for i in range(8):
        k = min(n - 1, int((i + .5) * n / 8))
        row.paste(Image.fromarray(fr[k]).resize((170, 302)), (i * 172, 30))
        d.text((i * 172 + 5, 34), f"{k / FPS:.1f}", font=font, fill="yellow", stroke_width=2, stroke_fill="black")
    rows.append(row)
    g = [cv2.cvtColor(f, cv2.COLOR_RGB2GRAY) for f in fr]
    T = [np.eye(3)]
    for a, b in zip(g, g[1:]):
        m, p = np.eye(3), cv2.goodFeaturesToTrack(a, 300, .01, 7)
        if p is not None:
            q, s, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None, winSize=(21, 21))
            ok = s.ravel() == 1
            if ok.sum() > 10:
                A, _ = cv2.estimateAffinePartial2D(p[ok], q[ok], ransacReprojThreshold=1.5)
                if A is not None:
                    m[:2] = A
        T.append(m @ T[-1])
    sharp = [cv2.Laplacian(x, cv2.CV_64F).var() for x in g]
    win, res = min(n, int(2.5 * FPS)), []
    c = np.array([[0, 0, 1], [W, 0, 1], [0, H, 1], [W, H, 1]], float).T
    for s in range(0, n - win + 1, 4):
        e = 0
        for k in range(s, s + win, 3):
            q = T[s + win // 2] @ np.linalg.inv(T[k]) @ c
            e = max(e, abs(q[0] - c[0]).max() / W, abs(q[1] - c[1]).max() / H)
        res.append((round(float(1 / (1 - 2 * min(e, .45))), 2), round(s / FPS, 1), int(min(sharp[s:s + win]))))
    res.sort()
    pick = []
    for r in res:
        if all(abs(r[1] - p[1]) >= 1.5 for p in pick):
            pick.append(r)
        if len(pick) == 4:
            break
    table[name] = {"길이": round(n / FPS, 1), "안정구간": [{"시작": t, "필요확대": z, "선명도": q} for z, t, q in pick]}
    print(name, table[name]["안정구간"], flush=True)
for i in range(0, len(rows), 5):
    part = rows[i:i + 5]
    im = Image.new("RGB", (part[0].width, 336 * len(part)))
    for j, r in enumerate(part):
        im.paste(r, (0, j * 336))
    im.save(os.path.join(out, f"훑어보기_{i // 5 + 1}.png"))
json.dump(table, open(os.path.join(out, "안정구간.json"), "w"), ensure_ascii=False, indent=1)
