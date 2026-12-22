import json
import subprocess
import os
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

VIDEO_IN = "sample.mov"
JSON_IN = "result.json"
VIDEO_OUT = "output.mp4"
OVERLAY_DIR = Path("temp_overlays")
OVERLAY_DIR.mkdir(exist_ok=True)

# 맥북 기본 한글 폰트
FONT_PATH = "/System/Library/Fonts/AppleSDGothicNeo.ttc"

# 1. result.json 불러오기
with open(JSON_IN, "r", encoding="utf-8") as f:
    data = json.load(f)

scenes = data.get("scenes", [])
if not scenes:
    raise ValueError("❌ result.json에 scenes 데이터가 없습니다.")

# 2. 영상 해상도 및 총 길이 확인 (회전 메타데이터 반영)
probe = subprocess.run(
    [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "format=duration:stream=width,height",
        "-of", "json", VIDEO_IN
    ],
    capture_output=True, text=True, check=True
)
info = json.loads(probe.stdout)
total_duration = float(info["format"]["duration"])
segment_len = total_duration / len(scenes)

# 세로 영상 기준 자막 이미지 크기 (1080x1920)
W, H = 1080, 1920
font = ImageFont.truetype(FONT_PATH, 46)

print(f"🎬 영상 길이: {total_duration:.1f}초 / 장면 {len(scenes)}개 (장면당 약 {segment_len:.1f}초)")

# 3. 각 장면별 투명 자막 PNG 생성
png_paths = []
for i, scene in enumerate(scenes):
    caption = scene.get("recommended_caption_ko", "").strip()
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 텍스트 크기 측정 및 가운데 정렬
    bbox = draw.textbbox((0, 0), caption, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (W - tw) // 2
    y = int(H * 0.78)

    # 반투명 둥근 검은 박스
    pad_x, pad_y = 32, 20
    draw.rounded_rectangle(
        [x - pad_x, y - pad_y, x + tw + pad_x, y + th + pad_y],
        radius=20,
        fill=(0, 0, 0, 160),
    )
    # 흰색 글자
    draw.text((x, y), caption, font=font, fill=(255, 255, 255, 255))

    png_path = OVERLAY_DIR / f"cap_{i:02d}.png"
    img.save(png_path)
    png_paths.append(png_path)

# 4. ffmpeg overlay 명령어 구성
inputs = ["-i", VIDEO_IN]
for p in png_paths:
    inputs.extend(["-i", str(p)])

# 원본 영상을 1080x1920 세로 크기로 맞추고, 순서대로 자막 PNG를 시간에 맞춰 얹기
filter_parts = [f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}[v0]"]
prev = "v0"
for i in range(len(png_paths)):
    start = i * segment_len
    end = (i + 1) * segment_len
    nxt = f"v{i+1}"
    filter_parts.append(
        f"[{prev}][{i+1}:v]overlay=0:0:enable='between(t,{start:.2f},{end:.2f})'[{nxt}]"
    )
    prev = nxt

filter_complex = ";".join(filter_parts)

print("⚙️ 자막 합성 및 output.mp4 렌더링 중...")
cmd = [
    "ffmpeg", "-y",
    *inputs,
    "-filter_complex", filter_complex,
    "-map", f"[{prev}]",
    "-map", "0:a:0?",
    "-c:v", "libx264", "-pix_fmt", "yuv420p",
    "-c:a", "aac",
    VIDEO_OUT
]

subprocess.run(cmd, check=True)
print(f"🎉 완성! '{VIDEO_OUT}' 파일이 생성되었습니다. Finder나 VS Code에서 재생해 보세요!")
