import json
import subprocess
import sys
import shutil
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

# 실행 인자: python render.py [언어] [영상경로] [작업폴더(선택)]
lang = sys.argv[1].lower() if len(sys.argv) > 1 else "ko"
VIDEO_IN = sys.argv[2] if len(sys.argv) > 2 else "sample.mov"
JOB_DIR = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(".")
JOB_DIR.mkdir(parents=True, exist_ok=True)

JSON_IN = JOB_DIR / "result.json"
OVERLAY_DIR = JOB_DIR / f"temp_overlays_{lang}"
VIDEO_OUT = JOB_DIR / f"output_{lang}.mp4"
CAPTION_KEY = f"recommended_caption_{lang}"

if lang not in ("ko", "en", "ja", "zh"):
    print("❌ 지원하지 않는 언어입니다. ko, en, ja, zh 중 하나를 입력하세요.")
    sys.exit(1)

if not Path(VIDEO_IN).exists():
    print(f"❌ 영상 파일을 찾을 수 없습니다: {VIDEO_IN}")
    sys.exit(1)

if not JSON_IN.exists():
    print(f"❌ result.json 파일을 찾을 수 없습니다: {JSON_IN}")
    sys.exit(1)

# 언어별 폰트 후보 (서버 배포 대비 fonts/ 폴더 우선 탐색 -> 시스템 폰트)
FONT_CANDIDATES = {
    "ko": ["fonts/ko.ttf", "fonts/ko.otf", "/System/Library/Fonts/AppleSDGothicNeo.ttc"],
    "en": ["fonts/en.ttf", "fonts/ko.ttf", "/System/Library/Fonts/AppleSDGothicNeo.ttc", "/System/Library/Fonts/Helvetica.ttc"],
    "ja": ["fonts/ja.ttf", "fonts/ja.otf", "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/AppleSDGothicNeo.ttc"],
    "zh": ["fonts/zh.ttf", "fonts/zh.otf", "/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Medium.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc"],
}

font_path = next((p for p in FONT_CANDIDATES[lang] if Path(p).exists()), None)
if not font_path:
    raise FileNotFoundError(f"❌ '{lang}' 언어용 폰트를 찾을 수 없습니다.")

with open(JSON_IN, "r", encoding="utf-8") as f:
    data = json.load(f)

scenes = data.get("scenes", [])
if not scenes:
    raise ValueError("❌ result.json에 scenes 데이터가 없습니다.")

probe = subprocess.run(
    [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "format=duration",
        "-of", "json", VIDEO_IN
    ],
    capture_output=True, text=True, check=True
)
info = json.loads(probe.stdout)
total_duration = float(info["format"]["duration"])
segment_len = total_duration / len(scenes)

W, H = 1080, 1920
font = ImageFont.truetype(font_path, 46)
MAX_TEXT_WIDTH = int(W * 0.78)

def wrap_text(text: str, draw: ImageDraw.ImageDraw, font: ImageFont.FreeTypeFont, max_width: int) -> str:
    if draw.textbbox((0, 0), text, font=font)[2] <= max_width:
        return text
    units = text.split(" ") if " " in text else list(text)
    joiner = " " if " " in text else ""
    lines = []
    current = ""
    for u in units:
        candidate = (current + joiner + u).strip() if current else u
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = u
    if current:
        lines.append(current)
    return "\n".join(lines)

print(f"🌐 언어: {lang.upper()} | 폰트: {Path(font_path).name}")
print(f"🎬 영상 길이: {total_duration:.1f}초 / 장면 {len(scenes)}개")

if OVERLAY_DIR.exists():
    shutil.rmtree(OVERLAY_DIR)
OVERLAY_DIR.mkdir(parents=True, exist_ok=True)

png_paths = []
for i, scene in enumerate(scenes):
    raw_caption = scene.get(CAPTION_KEY, "").strip()
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    caption = wrap_text(raw_caption, draw, font, MAX_TEXT_WIDTH)
    bbox = draw.multiline_textbbox((0, 0), caption, font=font, spacing=12, align="center")
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (W - tw) // 2
    y = int(H * 0.72)

    pad_x, pad_y = 32, 20
    draw.rounded_rectangle(
        [x - pad_x, y - pad_y, x + tw + pad_x, y + th + pad_y],
        radius=20,
        fill=(0, 0, 0, 160),
    )
    draw.multiline_text((x, y), caption, font=font, fill=(255, 255, 255, 255), spacing=12, align="center")

    png_path = OVERLAY_DIR / f"cap_{lang}_{i:02d}.png"
    img.save(png_path)
    png_paths.append(png_path)

inputs = ["-i", VIDEO_IN]
for p in png_paths:
    inputs.extend(["-i", str(p)])

filter_parts = [f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}[v0]"]
prev = "v0"
for i, scene in enumerate(scenes):
    start = scene.get("start_sec", i * segment_len)
    end = scene.get("end_sec", (i + 1) * segment_len)
    nxt = f"v{i+1}"
    print(f"   - 장면 {i+1}: {start:.2f}초 ~ {end:.2f}초")
    filter_parts.append(
        f"[{prev}][{i+1}:v]overlay=0:0:enable='between(t,{start:.2f},{end:.2f})'[{nxt}]"
    )
    prev = nxt

filter_complex = ";".join(filter_parts)

print(f"⚙️ 자막 합성 및 {VIDEO_OUT} 렌더링 중...")
cmd = [
    "ffmpeg", "-y",
    *inputs,
    "-filter_complex", filter_complex,
    "-map", f"[{prev}]",
    "-map", "0:a:0?",
    "-c:v", "libx264", "-pix_fmt", "yuv420p",
    "-c:a", "aac",
    str(VIDEO_OUT)
]

try:
    subprocess.run(cmd, check=True)
    print(f"🎉 완성! '{VIDEO_OUT}' 파일이 생성되었습니다.")
finally:
    if OVERLAY_DIR.exists():
        shutil.rmtree(OVERLAY_DIR)
