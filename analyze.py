import os
import sys
import cv2
import json
import base64
from pathlib import Path
from dotenv import load_dotenv
from anthropic import Anthropic
from scenedetect import detect, ContentDetector

# 1. 환경변수 및 Claude 클라이언트 준비
load_dotenv()
api_key = os.getenv("ANTHROPIC_API_KEY")
if not api_key:
    raise ValueError("❌ .env 파일에서 ANTHROPIC_API_KEY를 찾을 수 없습니다.")
client = Anthropic(api_key=api_key)

# 2. 분석할 영상 파일 경로 (명령어 뒤에 안 적으면 기본값 sample.mov)
video_path = sys.argv[1] if len(sys.argv) > 1 else "sample.mov"
scenes_dir = Path("scenes")
scenes_dir.mkdir(exist_ok=True)

# 이전 실행 이미지 정리
for old_img in scenes_dir.glob("*.jpg"):
    old_img.unlink()

print(f"🎬 1단계: '{video_path}' 장면 추출 중...")
scene_list = detect(video_path, ContentDetector(threshold=27.0))
cap = cv2.VideoCapture(video_path)

image_paths = []
if len(scene_list) == 0:
    print("ℹ️ 컷 전환이 없어 2초 간격으로 대표 이미지를 추출합니다.")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    step = int(fps * 2)
    for idx, frame_idx in enumerate(range(0, total_frames, step), start=1):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, frame = cap.read()
        if not ret:
            break
        save_path = scenes_dir / f"scene_{idx:02d}.jpg"
        cv2.imwrite(str(save_path), frame)
        image_paths.append(save_path)
else:
    for i, (start_time, end_time) in enumerate(scene_list, start=1):
        mid_frame = (start_time.get_frames() + end_time.get_frames()) // 2
        cap.set(cv2.CAP_PROP_POS_FRAMES, mid_frame)
        ret, frame = cap.read()
        if ret:
            save_path = scenes_dir / f"scene_{i:02d}.jpg"
            cv2.imwrite(str(save_path), frame)
            image_paths.append(save_path)

cap.release()
image_paths = image_paths[:6]  # 비용 절약을 위해 최대 6장만 분석
print(f"✅ 총 {len(image_paths)}장 추출 완료!")

# 3. Claude API 전송
print(f"🤖 2단계: Claude API({len(image_paths)}장) 분석 및 다국어 자막 생성 중...")
content_blocks = []
for idx, img_path in enumerate(image_paths, start=1):
    with open(img_path, "rb") as f:
        img_b64 = base64.standard_b64encode(f.read()).decode("utf-8")
    content_blocks.append({"type": "text", "text": f"[장면 {idx}: {img_path.name}]"})
    content_blocks.append({
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": img_b64,
        },
    })

prompt = """
위 이미지들은 서울 성수동 카페 '테스트 카페'에서 촬영된 세로 홍보 영상의 장면들입니다.
각 장면을 분석해서 아래 형식의 순수 JSON으로만 응답해 주세요. (다른 설명 문구 금지)

{
  "store_name": "테스트 카페",
  "overall_mood": "영상의 전체적인 분위기 한 줄 요약",
  "scenes": [
    {
      "image": "scene_01.jpg",
      "description": "장면에 보이는 핵심 요소 설명",
      "recommended_caption_ko": "한국어 숏폼 자막",
      "recommended_caption_en": "English short-form caption",
      "recommended_caption_ja": "日本語のショート動画キャプション",
      "recommended_caption_zh": "中文短视频字幕"
    }
  ]
}
"""
content_blocks.append({"type": "text", "text": prompt})

response = client.messages.create(
    model="claude-sonnet-5-5",
    max_tokens=4000,
    messages=[{"role": "user", "content": content_blocks}],
)

result_text = response.content[0].text.strip()
if result_text.startswith("```"):
    result_text = result_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

with open("result.json", "w", encoding="utf-8") as f:
    f.write(result_text)

print("🎉 완료! 'result.json' 파일이 최신 결과로 저장되었습니다.")
