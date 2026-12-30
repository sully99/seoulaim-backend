"""여러 화면이 함께 쓰는 입력 처리"""
import json
import os
import subprocess
import threading
import time
import unicodedata

# 손님이 보는 화면의 주소 (Vercel)
SITE_URL = os.environ.get("SITE_URL", "https://seoulaim-m1-kappa.vercel.app").rstrip("/")

# 512MB 서버라서 영상 작업은 한 번에 하나만 돌린다
WORK_LOCK = threading.Lock()


class InputError(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 입력 오류"""


def clean(value):
    """자막 글꼴에 없는 이모지와, make.py가 빈칸으로 오해하는 중괄호를 뺀다."""
    value = unicodedata.normalize("NFC", str(value or ""))
    keep = (
        " " if c.isspace() else c
        for c in value
        if c.isspace() or (c not in "{}\u20e3" and unicodedata.category(c) not in ("So", "Cs", "Co", "Cn", "Cc", "Cf")
                           and not 0xFE00 <= ord(c) <= 0xFE0F and not 0x1F3FB <= ord(c) <= 0x1F3FF)
    )
    return " ".join("".join(keep).split())


def video_seconds(path):
    """영상 길이(초). 읽을 수 없는 파일이면 0."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_type:format=duration",
         "-of", "json", path],
        capture_output=True, text=True,
    ).stdout
    try:
        data = json.loads(out)
        return float(data["format"]["duration"]) if data.get("streams") else 0
    except (ValueError, KeyError):
        return 0


def save_videos(uploads, folder):
    """올린 영상을 저장하고 [(파일 이름, 길이 초), ...]를 돌려준다."""
    saved = []
    for i, f in enumerate(uploads, start=1):
        # 휴대폰은 여러 영상에 같은 이름을 붙이기도 해서 번호를 앞에 단다
        name = f"{i:02d}_{os.path.basename(f.filename)}"
        path = os.path.join(folder, name)
        f.save(path)
        seconds = video_seconds(path)
        if seconds <= 0:
            raise InputError(f"{i}번째 영상을 읽을 수 없습니다. 다른 영상으로 다시 시도해 주세요.")
        saved.append((name, seconds))
    return saved


def save_status(job_dir, name="status", **status):
    """내부용 작업의 진행 상태를 화면이 읽을 파일로 남긴다. 지시서는 status, 영상은 render."""
    tmp = os.path.join(job_dir, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({**status, "time": time.time()}, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(job_dir, name + ".json"))
