"""장면 하나를 보정해 중간 파일로 만든다. make.py가 장면마다 따로 띄운다.
영상 처리 라이브러리가 쓴 메모리는 이 프로그램이 끝날 때 모두 돌아간다."""
import json
import os
import sys
import cv2
import numpy as np
from scipy.ndimage import gaussian_filter1d, median_filter
from media import FPS, H, OH, OW, W

S = 4                                   # 움직임 분석은 1/4 크기
w, h = W // S, H // S
MOVING = 0.12                           # 한 장면에서 화면의 이만큼 넘게 움직이면 손떨림이 아니라 카메라 이동으로 본다
MAX_ZOOM = 1.6                          # 보정하느라 이보다 크게 확대해야 하면 화질과 구도가 무너진다


def frames(src, n, ww, hh, gray=False):
    """media.shrink가 풀어 둔 JPEG를 한 장씩 읽는다. ffmpeg를 함께 띄우지 않으려는 것이다."""
    for name in sorted(os.listdir(src))[:n]:
        f = cv2.imread(os.path.join(src, name), cv2.IMREAD_GRAYSCALE if gray else cv2.IMREAD_COLOR)
        yield cv2.resize(f, (ww, hh), interpolation=cv2.INTER_AREA if f.shape[1] > ww else cv2.INTER_LINEAR)


class Writer:
    """보정한 화면을 JPEG로 이어 쓴다. 인코더를 동시에 띄우지 않으려고 파일로 한 번 내려놓는다."""
    def __init__(self, path):
        self.f = open(path, "wb")

    def add(self, f):
        self.f.write(cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 98,
                                              cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444])[1])

    def close(self):
        self.f.close()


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
    # 여기서는 대강만 맞춘다. 제작 시간 대부분이 드는 곳이라 절반 크기에서 특징점 800개만 보고, 세밀하게는 아래에서 다시 맞춘다.
    sift, bf = cv2.SIFT_create(800), cv2.BFMatcher()
    half = [cv2.resize(x, (w // 2, h // 2), interpolation=cv2.INTER_AREA) for x in g]
    kr, dr = sift.detectAndCompute(half[r], None)
    P, last = [], [1, 0, 0, 0]
    for x in half:
        k, de = sift.detectAndCompute(x, None)
        m = []
        if de is not None and dr is not None and len(k) > 1 and len(kr) > 1:
            m = [q[0] for q in bf.knnMatch(de, dr, k=2) if len(q) == 2 and q[0].distance < .75 * q[1].distance]
        A = None
        if len(m) >= 12:
            A, _ = cv2.estimateAffinePartial2D(np.float32([k[a.queryIdx].pt for a in m]),
                                               np.float32([kr[a.trainIdx].pt for a in m]),
                                               ransacReprojThreshold=1.5, maxIters=5000)
        if A is not None:
            last = [A[0, 0], A[1, 0], A[0, 2] * 2 * S, A[1, 2] * 2 * S]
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


def drift(T):
    """화면 가운데가 프레임마다 움직인 만큼을 쌓은 길. path_of는 처음 가운데를 끝까지 좇아서, 길게 훑으면 작은 회전 오차가 큰 떨림으로 부푼다."""
    P = [np.zeros(4)]
    for a, b in zip(T, T[1:]):
        m = b @ np.linalg.inv(a)
        x, y, _ = m @ np.array([w / 2, h / 2, 1.])
        P.append(P[-1] + [x - w / 2, y - h / 2, np.arctan2(m[1, 0], m[0, 0]), np.log(np.hypot(m[0, 0], m[1, 0]))])
    return np.array(P)


def follow(g, sigma=9):
    """카메라 이동은 살리고 떨림만 없앤다."""
    P = drift(steps(g))
    Q = gaussian_filter1d(P, sigma, axis=0, mode="nearest")
    Ms = []
    for x, y, turn, zoom in Q - P:
        # 화면 가운데를 축으로 돌린다
        k = np.exp(zoom)
        co, si = k * np.cos(turn), k * np.sin(turn)
        Ms.append(np.array([[co, -si, (w / 2 + x - co * w / 2 + si * h / 2) * S], [si, co, (h / 2 + y - si * w / 2 - co * h / 2) * S], [0, 0, 1]]))
    return Ms


def crop(Ms, z0, cx, cy):
    """보정 후 빈 가장자리가 보이지 않는 가장 넓은 화면을 고른다. 없으면 None."""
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
    return None


def moving(g):
    """일부러 카메라를 움직인 장면인지. 이런 장면을 고정하면 가까운 것과 먼 것이 따로 밀려 화면이 출렁인다."""
    P = gaussian_filter1d(drift(steps(g)), 5, axis=0, mode="nearest")
    x, y, _, zoom = np.ptp(P, axis=0)
    return x > MOVING * w or y > MOVING * h or zoom > MOVING


def steady(g, mode, z0, cx, cy):
    """(프레임마다의 보정, 확대, 자르기). 카메라가 움직이며 찍은 장면은 한자리에 고정할 수 없다.
    너무 많이 잘라 내야 하면 떨림만 없애고, 그래도 안 되면 원본 움직임을 그대로 둔다."""
    for how in (lock, follow) if mode == "고정" and not moving(g) else (follow,):
        Ms = how(g)
        found = crop(Ms, z0, cx, cy)
        if found and found[0] <= max(z0, MAX_ZOOM):
            return Ms, *found
    Ms = [np.eye(3)] * len(g)
    return Ms, *crop(Ms, z0, cx, cy)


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
        g = list(frames(path, n, w, h, True))
        best = int(np.argmax([cv2.Laplacian(x, cv2.CV_64F).var() for x in g]))
        f = next(f for j, f in enumerate(frames(path, best + 1, W, H)) if j == best)
        f = blur_faces(f, t0 + best / FPS, face)
        for i in range(N):
            z = z0 + .05 * i / max(1, N - 1)
            k = OW * z / W
            x0, y0 = min(max(cx * W - OW / 2 / k, 0), W - OW / k), min(max(cy * H - OH / 2 / k, 0), H - OH / k)
            done(cv2.warpAffine(f, np.float64([[k, 0, -x0 * k], [0, k, -y0 * k]]), (OW, OH), flags=cv2.INTER_CUBIC))
    else:
        g = list(frames(path, n, w, h, True))
        n = len(g)
        Ms, z, T = steady(g, mode, z0, cx, cy)
        pos = np.arange(N) * ((n - 1) / max(1, N - 1) if abs(n - N) > 1 else 1)
        pos, i, prev = np.minimum(pos, n - 1), 0, None
        for j, f in enumerate(frames(path, n, W, H)):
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
    g = list(frames(path, round(s["끝"] * FPS) + 10, w, h, True))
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
    for j, f in enumerate(frames(path, n, OW, OH)):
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


if __name__ == "__main__":
    scene, src, dst, seconds = sys.argv[1:]
    print(make_clip(json.loads(scene), src, dst, float(seconds)))
