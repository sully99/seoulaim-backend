#!/usr/bin/env python3
"""편집 지시서(JSON) 하나로 맛집 숏폼을 만든다.
  python3 make.py 지시서.json --check     빠진 곳과 위험한 문구만 점검
  python3 make.py 지시서.json --preview   보정 없이 자막 위치만 빠르게 확인 (확인_자막.png)
  python3 make.py 지시서.json             영상 출력 + 확인_완성.png
  python3 make.py 지시서.json --only 3,5  해당 장면만 다시 보정하고 나머지는 재사용"""
import hashlib
import json
import os
import re
import subprocess
import sys
import cv2
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter1d, median_filter
import music
import text

OW, OH, FPS = text.W, text.H, 30
W, H, S = 1728, 3072, 4                 # 작업 해상도, 움직임 분석은 1/4 크기
w, h = W // S, H // S
GRADE = "eq=contrast=1.05:brightness=0.03:saturation=1.15,colorbalance=rm=0.03:bm=-0.03"
HERE = os.path.dirname(os.path.abspath(__file__))
MODES = ("고정", "이동", "배속", "사진")


def run(cmd):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + cmd, check=True)


def duration(p):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p]))


def frames(path, t0, n, ww, hh, fmt):
    c = 3 if fmt == "bgr24" else 1
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", f"{t0:.4f}", "-i", path, "-map", "0:v:0", "-vf",
                          f"fps={FPS},scale={ww}:{hh}:force_original_aspect_ratio=increase:flags=area,crop={ww}:{hh},format={fmt}",
                          "-frames:v", str(n), "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
    while True:
        b = p.stdout.read(ww * hh * c)
        if len(b) < ww * hh * c:
            break
        yield np.frombuffer(b, np.uint8).reshape((hh, ww, 3) if c == 3 else (hh, ww))
    p.stdout.close()
    p.wait()


class Writer:
    def __init__(self, path):
        self.p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{OW}x{OH}",
                                   "-r", str(FPS), "-i", "-", "-vf", GRADE + ",format=yuv420p", "-c:v", "libx264",
                                   "-preset", "veryfast", "-crf", "12", path], stdin=subprocess.PIPE)

    def add(self, f):
        self.p.stdin.write(f.tobytes())

    def close(self):
        self.p.stdin.close()
        self.p.wait()


# ---------- 흐림(얼굴) ----------
def soften(f, mask, sigma):
    k = 4
    s = cv2.resize(f, (f.shape[1] // k, f.shape[0] // k), interpolation=cv2.INTER_AREA)
    s = cv2.resize(cv2.GaussianBlur(s, (0, 0), sigma), (f.shape[1], f.shape[0])).astype(np.uint16)
    a = cv2.resize(cv2.GaussianBlur(mask, (0, 0), 4), (f.shape[1], f.shape[0]))[..., None].astype(np.uint16)
    return ((f.astype(np.uint16) * (255 - a) + s * a) // 255).astype(np.uint8)


def blur_faces(f, t, tracks):
    """얼굴흐림: 원본 화면 기준 0~1 좌표. 시각에 따라 따라간다."""
    hh, ww = f.shape[:2]
    m = np.zeros((hh // 4, ww // 4), np.uint8)
    for k in tracks:
        if k["시각"][0] <= t <= k["시각"][-1]:
            x, y = np.interp(t, k["시각"], k["x"]), np.interp(t, k["시각"], k["y"])
            r = k.get("크기", .09) * ww / 4
            cv2.ellipse(m, (int(x * ww / 4), int(y * hh / 4)), (int(r), int(r * 1.35)), 0, 0, 360, 255, -1)
    return soften(f, m, 6 * ww / 1080) if m.any() else f


def blur_screen(f, boxes):
    """화면흐림: 완성 화면 기준 0~1 좌표의 네모 [왼쪽, 위, 오른쪽, 아래]"""
    m = np.zeros((OH // 4, OW // 4), np.uint8)
    for a, b, c, d in boxes:
        cv2.rectangle(m, (int(a * OW / 4), int(b * OH / 4)), (int(c * OW / 4), int(d * OH / 4)), 255, -1)
    return soften(f, m, 2.4)


# ---------- 흔들림 보정 ----------
def mat(p):
    a, b, x, y = p
    return np.array([[a, -b, x], [b, a, y], [0, 0, 1.]])


def small(M):
    q = M.copy()
    q[:2, 2] /= S
    return q[:2]


def lock(g):
    """모든 프레임을 가운데 프레임에 맞춘다(삼각대 느낌)."""
    N, r = len(g), len(g) // 2
    sift, bf = cv2.SIFT_create(2500), cv2.BFMatcher()
    kr, dr = sift.detectAndCompute(g[r], None)
    P, last = [], [1, 0, 0, 0]
    for x in g:
        k, de = sift.detectAndCompute(x, None)
        m = []
        if de is not None and dr is not None and len(k) > 1 and len(kr) > 1:
            m = [q[0] for q in bf.knnMatch(de, dr, k=2) if len(q) == 2 and q[0].distance < .75 * q[1].distance]
        A = None
        if len(m) >= 12:
            A, _ = cv2.estimateAffinePartial2D(np.float32([k[a.queryIdx].pt for a in m]),
                                               np.float32([kr[a.trainIdx].pt for a in m]),
                                               ransacReprojThreshold=2.5, maxIters=5000)
        if A is not None:
            last = [A[0, 0], A[1, 0], A[0, 2] * S, A[1, 2] * S]
        P.append(last)
    P = [list(q) for q in median_filter(np.array(P, float), size=(5, 1), mode="nearest")]
    p0 = cv2.goodFeaturesToTrack(g[r], 1500, .005, 7)
    lk = dict(winSize=(25, 25), maxLevel=3)
    for _ in range(2 if p0 is not None else 0):
        for j in range(N):
            M = mat(P[j])
            wg = cv2.warpAffine(g[j], small(M), (w, h), borderMode=cv2.BORDER_REPLICATE)
            q, s1, _e = cv2.calcOpticalFlowPyrLK(g[r], wg, p0, None, **lk)
            b0, s2, _e = cv2.calcOpticalFlowPyrLK(wg, g[r], q, None, **lk)
            ok = (s1.ravel() == 1) & (s2.ravel() == 1) & (np.linalg.norm((b0 - p0).reshape(-1, 2), axis=1) < .5)
            if ok.sum() < 30:
                continue
            A, mk = cv2.estimateAffinePartial2D(q[ok], p0[ok], ransacReprojThreshold=1.2, maxIters=5000)
            if A is None or mk.sum() < 25:
                continue
            B = np.eye(3)
            B[:2] = A
            B[:2, 2] *= S
            M = B @ M
            P[j] = [M[0, 0], M[1, 0], M[0, 2], M[1, 2]]
    P = median_filter(np.array(P), size=(3, 1), mode="nearest")
    k = cv2.getGaussianKernel(5, .7).ravel()
    P = np.stack([np.convolve(np.pad(P[:, c], 2, "edge"), k, "valid") for c in range(4)], 1)
    return [mat(p) for p in P]


def steps(g, thr=1.5):
    T = [np.eye(3)]
    for a, b in zip(g, g[1:]):
        m, p = np.eye(3), cv2.goodFeaturesToTrack(a, 800, .01, 6)
        if p is not None:
            q, s, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None, winSize=(31, 31), maxLevel=4)
            ok = s.ravel() == 1
            if ok.sum() > 10:
                A, _ = cv2.estimateAffinePartial2D(p[ok], q[ok], ransacReprojThreshold=thr)
                if A is not None:
                    m[:2] = A
        T.append(m @ T[-1])
    return T


def path_of(T):
    P = []
    for m in T:
        q = m @ np.array([w / 2, h / 2, 1.])
        P.append([q[0], q[1], np.arctan2(m[1, 0], m[0, 0]), np.log(np.hypot(m[0, 0], m[1, 0]))])
    return np.array(P)


def follow(g, sigma=9):
    """카메라 이동은 살리고 떨림만 없앤다."""
    P = path_of(steps(g))
    Q = gaussian_filter1d(P, sigma, axis=0, mode="nearest")
    Q[:, 2] = P[:, 2].mean()
    Ms = []
    for a, b in zip(P, Q):
        k, r = np.exp(b[3] - a[3]), b[2] - a[2]
        co, si = k * np.cos(r), k * np.sin(r)
        Ms.append(np.array([[co, -si, (b[0] - co * a[0] + si * a[1]) * S], [si, co, (b[1] - si * a[0] - co * a[1]) * S], [0, 0, 1]]))
    return Ms


def crop(Ms, z0, cx, cy):
    """보정 후 빈 가장자리가 보이지 않는 가장 넓은 화면을 고른다."""
    D = np.diag([1 / 8, 1 / 8, 1])
    ok = np.ones((H // 8, W // 8), np.uint8)
    for m in Ms:
        ok &= cv2.warpAffine(np.ones_like(ok), (D @ m @ np.linalg.inv(D))[:2], (W // 8, H // 8), flags=cv2.INTER_NEAREST)
    I = cv2.integral(ok)
    for z in np.arange(max(1.0, z0), 4, .02):
        a, b = int(W / 8 / z), int(H / 8 / z)
        t = I[b:, a:] - I[:-b, a:] - I[b:, :-a] + I[:-b, :-a]
        yy, xx = np.where(t >= a * b * .9995)
        if len(yy):
            q = np.argmin((yy + b / 2 - H / 8 * cy) ** 2 + (xx + a / 2 - W / 8 * cx) ** 2)
            k = OW * z * 1.005 / W
            return z, np.array([[k, 0, -xx[q] * 8 * k], [0, k, -yy[q] * 8 * k], [0, 0, 1]])
    raise SystemExit("흔들림이 너무 커서 보정할 수 없습니다. 다른 구간을 고르세요.")


def make_clip(s, path, out, sec):
    mode, t0, t1 = s["방식"], s["시작"], s["끝"]
    N, n = round(sec * FPS), max(2, round((t1 - t0) * FPS))
    z0, (cx, cy) = s.get("확대", 1.05), s.get("중심", [.5, .5])
    wr = Writer(out)
    done = lambda f: wr.add(blur_screen(f, s["화면흐림"]) if s.get("화면흐림") else f)
    face = s.get("얼굴흐림", [])
    if mode == "배속":
        z = walk(s, path, N, n, done, face)
    elif mode == "사진":
        g = list(frames(path, t0, n, w, h, "gray"))
        best = int(np.argmax([cv2.Laplacian(x, cv2.CV_64F).var() for x in g]))
        f = blur_faces(next(frames(path, t0 + best / FPS, 1, W, H, "bgr24")), t0 + best / FPS, face)
        for i in range(N):
            z = z0 + .05 * i / max(1, N - 1)
            k = OW * z / W
            x0, y0 = min(max(cx * W - OW / 2 / k, 0), W - OW / k), min(max(cy * H - OH / 2 / k, 0), H - OH / k)
            done(cv2.warpAffine(f, np.float64([[k, 0, -x0 * k], [0, k, -y0 * k]]), (OW, OH), flags=cv2.INTER_CUBIC))
    else:
        g = list(frames(path, t0, n, w, h, "gray"))
        n = len(g)
        Ms = lock(g) if mode == "고정" else follow(g)
        z, T = crop(Ms, z0, cx, cy)
        pos = np.arange(N) * ((n - 1) / max(1, N - 1) if abs(n - N) > 1 else 1)
        pos, i, prev = np.minimum(pos, n - 1), 0, None
        for j, f in enumerate(frames(path, t0, n, W, H, "bgr24")):
            cur = cv2.warpAffine(blur_faces(f, t0 + j / FPS, face), (T @ Ms[j])[:2], (OW, OH),
                                 flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            while i < N and pos[i] <= j + 1e-6:
                u = pos[i] - (j - 1)
                done(cur if prev is None or u > .999 else cv2.addWeighted(prev, 1 - u, cur, u, 0))
                i += 1
            prev = cur
        while i < N:
            done(prev)
            i += 1
    wr.close()
    return z


def walk(s, path, N, n, done, face):
    """길 안내 배속: 구간마다 속도를 다르게 하고 부드럽게 이어 붙인다."""
    t0, Z = s["시작"], s.get("확대", 1.16)
    g = list(frames(path, 0, round(s["끝"] * FPS) + 10, w, h, "gray"))
    n = len(g)
    P = path_of(steps(g, 2))[:, :3]
    C = gaussian_filter1d(P, 18, axis=0, mode="nearest") - P
    lx, ly = w * (1 - 1 / Z) / 2 - 3, h * (1 - 1 / Z) / 2 - 3
    C = np.clip(C, [-lx, -ly, -.03], [lx, ly, .03])
    C = gaussian_filter1d(C, 1.2, axis=0)
    t = np.arange(0, s["끝"], 1 / 300)
    v = np.full(len(t), 5.)
    for a, b, sp in s.get("구간", []):
        v[(t >= a) & (t < b)] = sp
    v = gaussian_filter1d(v, 75, mode="nearest")
    o = np.cumsum((t >= t0) / v) / 300
    o *= N / FPS / o[-1]
    src = np.maximum(np.interp(np.arange(N) / FPS, o, t), t0)
    need = []
    for i in range(N):
        a, b = max(i - 1, 0), min(i + 1, N - 1)
        sp = (src[b] - src[a]) / (b - a) * FPS
        m = int(round(src[i] * FPS))
        need.append([min(n - 1, m + j) for j in range(max(1, int(round(sp * .4))))])
    last = {}
    for i, q in enumerate(need):
        for x in q:
            last[x] = i
    buf, i = {}, 0
    for j, f in enumerate(frames(path, 0, n, OW, OH, "bgr24")):
        if j in last:
            x, y, r = C[j]
            A = cv2.getRotationMatrix2D((OW / 2, OH / 2), -np.degrees(r), Z)
            A[:, 2] += np.array([x, y]) * OW / w * Z
            buf[j] = cv2.warpAffine(blur_faces(f, j / FPS, face), A, (OW, OH), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        while i < N and max(need[i]) <= j:
            a = np.zeros((OH, OW, 3), np.uint16)
            for q in need[i]:
                a += buf[q]
            done((a // len(need[i])).astype(np.uint8))
            i += 1
            for q in [q for q in buf if last[q] < i]:
                del buf[q]
    return Z


# ---------- 지시서 읽기와 점검 ----------
def load(path):
    d = json.load(open(path, encoding="utf-8"))
    base = os.path.join(os.path.dirname(os.path.abspath(path)), d["입력"].get("영상_폴더", ""))
    st = dict(text.STYLE)
    st.update({k: v for k, v in d.get("스타일", {}).items() if k in st})
    sc = [s for s in d["장면"] if s.get("사용", True)]
    err, warn = [], []
    reviews = d["입력"].get("손님_감상평", [])
    for i, s in enumerate(sc + [d["클로징"]], 1):
        end = s is d["클로징"]
        tag = "클로징" if end else f"장면 {i}({s.get('역할', '')})"
        if "감상평_번호" in s:
            k = s["감상평_번호"]
            r = reviews[k - 1] if isinstance(k, int) and 1 <= k <= len(reviews) else ""
            if not r:
                err.append(f"{tag}: 손님_감상평 {k}번이 비어 있습니다. 실제 감상평을 넣거나 이 장면의 '사용'을 false로 바꾸세요")
            else:
                print(f"감상평 대조: \"{r}\" -> {' / '.join(c[0] for c in s['자막'])}")
        if not s.get("영상"):
            err.append(f"{tag}: 영상 파일 이름이 비어 있습니다")
            continue
        p = find(base, s["영상"])
        if not os.path.exists(p):
            err.append(f"{tag}: 영상을 찾을 수 없습니다 - {s['영상']}")
            continue
        s["_path"] = p
        s.setdefault("방식", "고정")
        s["_sec"] = s["초"] if end else round(sum(c[1] for c in s["자막"]), 3)
        s["시작"] = float(s.get("시작") or 0)
        s["끝"] = float(s.get("끝") or s["시작"] + s["_sec"])
        if s["방식"] not in MODES:
            err.append(f"{tag}: 방식은 {', '.join(MODES)} 중 하나여야 합니다")
        if s["끝"] > duration(p) + .15:
            err.append(f"{tag}: 끝 {s['끝']}초가 영상 길이 {duration(p):.1f}초보다 깁니다")
        if not end:
            for c, sec in s["자막"]:
                if sec < .75:
                    warn.append(f"{tag}: '{c}' {sec}초는 읽기에 짧습니다")
                if text.width(c, st["설명문구_크기"], st["설명문구_자간"]) > text.MAX_W * OW:
                    warn.append(f"{tag}: '{c}'가 화면보다 깁니다. 둘로 나누세요")
    words = [d["상단"].get("제목", ""), d["상단"].get("박스", ""), d["클로징"]["문구"], d["클로징"]["가게이름"]]
    words += [c[0] for s in sc for c in s["자막"]]
    for x in words:
        if re.search(r"[{}]", x):
            err.append(f"아직 채우지 않은 문구: {x}")
    for x in words:
        if re.search(r"최고|가장|유일|1위|100%|전부 국내산|무료|원조|\d+초|\d+분", x):
            warn.append(f"사실 확인 필요: {x}")
    for p in d["입력"].get("사장님_포인트", []):
        if p.get("내용") and not p.get("사실확인"):
            warn.append(f"사장님께 확인 전인 포인트: {p['내용']}")
    return d, sc, st, err, warn


def find(base, name):
    """업로드하면서 이름 앞에 8자리 문자와 -가 붙은 파일도 원래 이름으로 찾는다."""
    p = os.path.join(base, name)
    if os.path.exists(p) or not os.path.isdir(base):
        return p
    hit = [f for f in os.listdir(base) if re.fullmatch("[0-9a-f]{8}-" + re.escape(name), f, re.I)]
    return os.path.join(base, hit[0]) if len(hit) == 1 else p


def layers(d, sc, st):
    t, caps = 0, []
    for i, s in enumerate(sc):
        for c, sec in s["자막"]:
            caps.append((t, t + sec, c, s.get("자막위치"), i))
            t = round(t + sec, 3)
    return caps, t


def sheet(ims, path, cols=9, cw=230):
    ch = cw * OH // OW
    o = Image.new("RGB", (cw * cols, ch * ((len(ims) + cols - 1) // cols)))
    for i, im in enumerate(ims):
        o.paste(im.convert("RGB").resize((cw, ch)), (i % cols * cw, i // cols * ch))
    o.save(path)


def main():
    args = sys.argv[1:]
    only = args[args.index("--only") + 1] if "--only" in args else None
    path = next(a for a in args if a.endswith(".json"))
    d, sc, st, err, warn = load(path)
    for x in dict.fromkeys(warn):
        print("확인:", x)
    if err:
        sys.exit("\n".join(["지시서를 고쳐야 합니다:"] + ["- " + x for x in err]))
    caps, E = layers(d, sc, st)
    T = round(E + d["클로징"]["초"], 3)
    print(f"장면 {len(sc)}개 + 클로징, 전체 {T}초")
    if "--check" in args:
        return
    here = os.path.dirname(os.path.abspath(path))
    hd = text.header(d["상단"].get("제목"), d["상단"].get("박스"), st)
    cl = text.closing(d["클로징"]["문구"], d["클로징"]["가게이름"], st)
    ims = [text.caption(c, b, st=st) for _, _, c, b, _ in caps]
    if "--preview" in args:
        out = []
        for (a, b, c, _, i), im in zip(caps + [(0, 0, "", None, -1)], ims + [cl]):
            s = d["클로징"] if i < 0 else sc[i]
            f = next(frames(s["_path"], min((s["시작"] + s["끝"]) / 2, s["끝"]), 1, OW, OH, "bgr24"))
            f = Image.fromarray(f[..., ::-1]).convert("RGBA")
            out.append(Image.alpha_composite(f if i < 0 else Image.alpha_composite(f, hd), im))
        sheet(out, os.path.join(here, "확인_자막.png"))
        return print("확인_자막.png")
    out = os.path.join(here, d["출력"])
    if os.path.abspath(out) in [s["_path"] for s in sc + [d["클로징"]]]:
        sys.exit("출력 이름이 원본 영상과 같습니다. 출력 이름을 바꾸세요.")
    tmp = os.path.join(here, "_작업")
    os.makedirs(tmp, exist_ok=True)
    clips = []
    for i, s in enumerate(sc + [d["클로징"]], 1):
        key = {k: v for k, v in s.items() if k not in ("자막", "자막위치", "역할", "고르는_기준", "문구", "가게이름", "감상평_번호", "사용")}
        p = os.path.join(tmp, hashlib.md5(json.dumps(key, sort_keys=True).encode()).hexdigest()[:12] + ".mp4")
        if not os.path.exists(p) or (only and str(i) in only.split(",")):
            z = make_clip(s, s["_path"], p + ".part.mp4", s["_sec"])
            os.replace(p + ".part.mp4", p)
            print(f"  {i}. {s.get('역할', '클로징')}: 확대 {z:.2f}" + ("  <- 화질이 떨어질 수 있음, 다른 구간 권장" if z > 1.9 else ""), flush=True)
        clips.append(p)
    snd = d.get("소리", {})
    music.make(T, f"{tmp}/music.wav")
    siz = .35 if snd.get("지글지글") else 0
    vol = 1 if snd.get("배경음악", True) else 0
    run(["-i", f"{tmp}/music.wav", "-stream_loop", "-1", "-i", os.path.join(HERE, "..", "assets", "sizzle.m4a"), "-filter_complex",
         f"[0]volume={vol}[m];[1]atrim=0:{T},asetpts=PTS-STARTPTS,volume={siz},afade=in:d=0.3,afade=out:st={E - .2:.3f}:d=0.6[s];"
         f"[m][s]amix=2:normalize=0{',loudnorm=I=-15:TP=-1.5' if vol or siz else ''},aresample=48000[a]",
         "-map", "[a]", "-t", str(T), f"{tmp}/mix.wav"])
    hd.save(f"{tmp}/hd.png")
    cl.save(f"{tmp}/cl.png")
    for i, im in enumerate(ims):
        im.save(f"{tmp}/{i}.png")
    n, cmd = len(clips), []
    for p in clips + [f"{tmp}/mix.wav", f"{tmp}/hd.png", f"{tmp}/cl.png"] + [f"{tmp}/{i}.png" for i in range(len(ims))]:
        cmd += ["-i", p]
    fl = "".join(f"[{i}]setpts=PTS-STARTPTS,setsar=1[v{i}];" for i in range(n)) + "".join(f"[v{i}]" for i in range(n))
    fl += f"concat=n={n}:v=1[x];[x][{n + 1}]overlay=0:0:enable='lt(t,{E - .001:.3f})'[b0];"
    for i, (a, b, *_r) in enumerate(caps):
        fl += f"[b{i}][{n + 3 + i}]overlay=0:0:enable='gte(t,{a - .001:.3f})*lt(t,{b - .001:.3f})'[b{i + 1}];"
    fl += f"[b{len(caps)}][{n + 2}]overlay=0:0:enable='gte(t,{E - .001:.3f})',format=yuv420p[v]"
    run(cmd + ["-filter_complex", fl, "-map", "[v]", "-map", f"{n}:a", "-frames:v", str(round(T * FPS)), "-c:v", "libx264",
               "-preset", "medium", "-crf", "17", "-maxrate", "16M", "-bufsize", "24M", "-colorspace", "bt709", "-color_primaries",
               "bt709", "-color_trc", "bt709", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out])
    pics = []
    for t in [(a + b) / 2 for a, b, *_r in caps] + [T - .05]:
        run(["-ss", f"{t:.3f}", "-i", out, "-frames:v", "1", f"{tmp}/f.png"])
        pics.append(Image.open(f"{tmp}/f.png").convert("RGB"))
    sheet(pics, os.path.join(here, "확인_완성.png"))
    print("완성:", out)


if __name__ == "__main__":
    main()
