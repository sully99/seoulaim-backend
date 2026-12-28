"""ffmpeg 공통 설정과 원본 읽기. 512MB 서버에서 돌도록 메모리를 아끼는 값은 여기서만 관리한다."""
import functools
import json
import os
import subprocess
import text

OW, OH, FPS = text.W, text.H, 30
W, H = 1728, 3072                       # 작업 해상도
GRADE = "eq=contrast=1.05:brightness=0.03:saturation=1.15,colorbalance=rm=0.03:bm=-0.03"
ONE = ["-threads", "1"]                 # ffmpeg는 스레드마다 프레임을 따로 들고 있다
QUEUE = ["-thread_queue_size", "1"]     # 기본값은 원본 크기 프레임을 8장씩 쌓아 둔다
FFMPEG = ["ffmpeg", "-v", "error", "-y", "-filter_threads", "1", "-filter_complex_threads", "1"]


def run(cmd):
    subprocess.run(FFMPEG + cmd, check=True)


@functools.cache
def out_queue():
    """출력 쪽 대기열도 줄인다. 이 설정을 출력에 쓸 수 없는 예전 ffmpeg(4.x)는 붙이면 멈추므로 되는지 먼저 본다."""
    p = subprocess.run(FFMPEG + ["-f", "lavfi", "-i", "color=s=16x16:d=0.1", *QUEUE, "-f", "null", "-"], capture_output=True)
    return QUEUE if p.returncode == 0 else []


def duration(p):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p]))


def rotation(p):
    """휴대폰 세로 영상은 가로로 저장되고 회전 정보가 따로 붙는다. 시계 방향 0, 90, 180, 270."""
    s = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", p]))["streams"][0]
    for x in s.get("side_data_list", []):
        if "rotation" in x:
            return round(-float(x["rotation"]) / 90) * 90 % 360
    return round(float(s.get("tags", {}).get("rotate", 0)) / 90) * 90 % 360


def fit(path, ww, hh):
    """세로 9:16으로 자르고, 원본이 더 클 때만 줄이고, 마지막에 돌린다.
    순서가 중요하다. 먼저 키우거나 먼저 돌리면 4K 프레임이 여러 장 더 메모리에 올라간다."""
    r = rotation(path)
    a, b = (hh, ww) if r % 180 else (ww, hh)
    turn = {0: "", 90: ",transpose=clock", 180: ",hflip,vflip", 270: ",transpose=cclock"}[r]
    return f"crop='min(iw,ih*{a}/{b})':'min(ih,iw*{b}/{a})',scale='trunc(min(iw,{a})/2)*2':'trunc(min(ih,{b})/2)*2':flags=area{turn},setsar=1"


def shrink(path, t0, n, out):
    """원본에서 필요한 구간만 작업 크기 JPEG로 풀어 둔다. 큰 원본을 푸는 일과 보정이 동시에 돌지 않게 한다."""
    os.makedirs(out)
    run(ONE + QUEUE + ["-noautorotate", "-ss", f"{t0:.4f}", "-i", path, "-map", "0:v:0", "-vf",
                       f"fps={FPS},{fit(path, W, H)},scale=out_color_matrix=bt601:out_range=pc,format=yuvj420p",
                       "-frames:v", str(n), "-c:v", "mjpeg", *ONE, "-qmin", "1", "-q:v", "1", *out_queue(), os.path.join(out, "%05d.jpg")])


def grade(path, out):
    """보정이 끝난 JPEG 묶음에 색감을 입혀 장면 파일로 만든다."""
    run(ONE + QUEUE + ["-f", "mjpeg", "-framerate", str(FPS), "-i", path, "-vf", GRADE + ",scale=out_range=tv,format=yuv420p",
                       "-c:v", "libx264", *ONE, "-preset", "ultrafast", "-crf", "12", *out_queue(), out])
