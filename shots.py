"""영상을 장면으로 나누고 장면마다 대표 사진을 한 장씩 뽑는다."""
import os
import re
import subprocess

FFMPEG = ["ffmpeg", "-v", "error", "-y", "-threads", "1", "-filter_threads", "1"]
CUT = 0.3            # 화면이 이만큼 바뀌면 다른 장면으로 본다 (0~1)
MIN_SECONDS = 1.0    # 이보다 짧은 조각은 앞 장면에 붙인다
MAX_SECONDS = 3.0    # 끊지 않고 찍은 영상은 이 길이쯤으로 나눈다
MAX_SHOTS = 24       # Claude에 보내는 사진 수. 비용을 막는 한도


def cut_times(path):
    """화면이 바뀌는 시각(초) 목록"""
    out = subprocess.run(
        ["ffmpeg", "-v", "info", "-threads", "1", "-filter_threads", "1", "-i", path, "-map", "0:v:0",
         "-vf", f"scale=256:-2:flags=area,select='gt(scene,{CUT})',showinfo", "-f", "null", "-"],
        capture_output=True, text=True, errors="replace", check=True,
    ).stderr
    return [float(t) for t in re.findall(r"showinfo.*?pts_time:([\d.]+)", out)]


def split(cuts, length, max_seconds):
    """[(시작, 끝), ...]"""
    edges = [0.0]
    for t in cuts:
        if t - edges[-1] >= MIN_SECONDS and length - t >= MIN_SECONDS:
            edges.append(t)
    edges.append(length)
    parts = []
    for a, b in zip(edges, edges[1:]):
        n = max(1, round((b - a) / max_seconds))
        parts += [(round(a + (b - a) * i / n, 2), round(a + (b - a) * (i + 1) / n, 2)) for i in range(n)]
    return parts


def find_shots(videos, folder, out_dir):
    """videos: [(파일 이름, 길이), ...]. 장면마다 {번호, 영상, 시작, 끝, 영상_길이, 사진}을 돌려준다."""
    os.makedirs(out_dir, exist_ok=True)
    cuts = {name: cut_times(os.path.join(folder, name)) for name, _ in videos}
    max_seconds = max(MAX_SECONDS, sum(length for _, length in videos) / MAX_SHOTS)
    found = [(name, length, a, b) for name, length in videos for a, b in split(cuts[name], length, max_seconds)]
    # 화면이 자주 바뀌는 영상은 그래도 한도를 넘는다. 전체에서 고르게 고른다.
    if len(found) > MAX_SHOTS:
        found = [found[i * len(found) // MAX_SHOTS] for i in range(MAX_SHOTS)]
    shots = []
    for i, (name, length, a, b) in enumerate(found, start=1):
        photo = f"{i:02d}.jpg"
        subprocess.run(FFMPEG + ["-ss", f"{(a + b) / 2:.2f}", "-i", os.path.join(folder, name), "-map", "0:v:0", "-frames:v", "1",
                                 "-vf", "scale=768:768:force_original_aspect_ratio=decrease:flags=area", "-q:v", "4",
                                 os.path.join(out_dir, photo)], check=True, capture_output=True)
        shots.append({"번호": i, "영상": name, "시작": a, "끝": b, "영상_길이": length, "사진": photo})
    return shots
