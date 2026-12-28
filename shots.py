"""영상을 장면으로 나누고 장면마다 대표 사진을 한 장씩 뽑는다."""
import os
import re
import subprocess
import cv2
import numpy as np

FFMPEG = ["ffmpeg", "-v", "error", "-y", "-threads", "1", "-filter_threads", "1"]
CUT = 0.3            # 화면이 이만큼 바뀌면 다른 장면으로 본다 (0~1)
MIN_SECONDS = 1.0    # 이보다 짧은 조각은 앞 장면에 붙인다
MAX_SECONDS = 3.0    # 끊지 않고 찍은 영상은 이 길이쯤으로 나눈다
SWEEP = 0.4          # 화면 크기의 이만큼을 한쪽으로 움직이면 훑는 장면으로 본다
MAX_SHOTS = 24       # Claude에 보내는 사진 수. 비용을 막는 한도


def cut_times(path):
    """화면이 바뀌는 시각(초) 목록"""
    out = subprocess.run(
        ["ffmpeg", "-v", "info", "-threads", "1", "-filter_threads", "1", "-i", path, "-map", "0:v:0",
         "-vf", f"scale=256:-2:flags=area,select='gt(scene,{CUT})',showinfo", "-f", "null", "-"],
        capture_output=True, text=True, errors="replace", check=True,
    ).stderr
    return [float(t) for t in re.findall(r"showinfo.*?pts_time:([\d.]+)", out)]


def travel(path, start, end):
    """카메라가 움직인 거리를 화면 크기에 대한 비율로 1/10초마다 쌓은 [(x, y), ...]. 물체가 아니라 화면 전체의 움직임을 본다."""
    w, h, fps = 180, 320, 10
    raw = subprocess.run(FFMPEG + ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", path, "-map", "0:v:0",
                                   "-vf", f"fps={fps},scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"],
                         check=True, capture_output=True).stdout
    g = np.frombuffer(raw, np.uint8)[:len(raw) // (w * h) * w * h].reshape(-1, h, w)
    at = [np.zeros(2)]
    for a, b in zip(g, g[1:]):
        p, move = cv2.goodFeaturesToTrack(a, 300, .01, 5), np.zeros(2)
        if p is not None:
            q, ok, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None, winSize=(21, 21), maxLevel=4)
            back, ok2, _ = cv2.calcOpticalFlowPyrLK(b, a, q, None, winSize=(21, 21), maxLevel=4)
            ok = (ok.ravel() == 1) & (ok2.ravel() == 1) & (np.linalg.norm((back - p).reshape(-1, 2), axis=1) < 1)
            if ok.sum() >= 15:
                move = np.median((q - p).reshape(-1, 2)[ok], 0) / (w, h)
        at.append(at[-1] + move)
    return np.array(at)


def sweep(path, start, end):
    """한쪽으로 쭉 훑으며 찍은 구간 (시작, 끝). 없으면 None. 이런 장면은 나누면 움직임이 끊겨 어색하다."""
    if end - start < MIN_SECONDS:
        return None
    at = travel(path, start, end)
    axis = int(np.argmax(np.ptp(at, axis=0)))
    x = at[:, axis] * np.sign(at[-1, axis] - at[0, axis])
    gone = x[-1] - x[0]
    # 많이 움직였고, 왔다 갔다 하지 않은 것만 훑는 장면으로 본다
    if gone < SWEEP or gone < .85 * np.abs(np.diff(x)).sum():
        return None
    a = start + max(0, int(np.argmax(x > x[0] + .02 * gone)) - 2) / 10
    b = start + min(len(x) - 1, int(np.argmax(x >= x[0] + .98 * gone)) + 2) / 10
    # 앞뒤에 남는 부분이 장면이 되기에 짧으면 함께 쓴다
    return round(a if a - start >= MIN_SECONDS else start, 2), round(b if end - b >= MIN_SECONDS else end, 2)


def split(path, cuts, length, max_seconds):
    """[(시작, 끝, 훑는 장면인지), ...]"""
    edges = [0.0]
    for t in cuts:
        if t - edges[-1] >= MIN_SECONDS and length - t >= MIN_SECONDS:
            edges.append(t)
    edges.append(length)
    parts = []

    def add(a, b):
        n = max(1, round((b - a) / max_seconds))
        parts.extend((round(a + (b - a) * i / n, 2), round(a + (b - a) * (i + 1) / n, 2), False) for i in range(n))

    for a, b in zip(edges, edges[1:]):
        found = sweep(path, a, b)
        if not found:
            add(a, b)
            continue
        if found[0] > a:
            add(a, found[0])
        parts.append((*found, True))
        if found[1] < b:
            add(found[1], b)
    return parts


def find_shots(videos, folder, out_dir):
    """videos: [(파일 이름, 길이), ...]. 장면마다 {번호, 영상, 시작, 끝, 영상_길이, 사진}을 돌려준다."""
    os.makedirs(out_dir, exist_ok=True)
    cuts = {name: cut_times(os.path.join(folder, name)) for name, _ in videos}
    max_seconds = max(MAX_SECONDS, sum(length for _, length in videos) / MAX_SHOTS)
    found = [(name, length, *part) for name, length in videos
             for part in split(os.path.join(folder, name), cuts[name], length, max_seconds)]
    # 화면이 자주 바뀌는 영상은 그래도 한도를 넘는다. 전체에서 고르게 고른다.
    if len(found) > MAX_SHOTS:
        found = [found[i * len(found) // MAX_SHOTS] for i in range(MAX_SHOTS)]
    shots = []
    for i, (name, length, a, b, swept) in enumerate(found, start=1):
        photo = f"{i:02d}.jpg"
        # 훑는 장면은 처음, 가운데, 끝을 나란히 붙여 무엇을 훑는지 보이게 한다
        cut = (["-ss", f"{a:.2f}", "-t", f"{b - a:.2f}"], f"fps=3/{b - a:.2f},scale=512:768:force_original_aspect_ratio=decrease:flags=area,tile=3x1") if swept else (
            ["-ss", f"{(a + b) / 2:.2f}"], "scale=768:768:force_original_aspect_ratio=decrease:flags=area")
        subprocess.run(FFMPEG + cut[0] + ["-i", os.path.join(folder, name), "-map", "0:v:0", "-vf", cut[1], "-frames:v", "1", "-q:v", "4",
                                          os.path.join(out_dir, photo)], check=True, capture_output=True)
        shots.append({"번호": i, "영상": name, "시작": a, "끝": b, "영상_길이": length, "사진": photo, "훑기": swept})
    return shots
