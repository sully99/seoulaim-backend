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

# 2. 실행 인자: python analyze.py [영상경로] [작업폴더(선택)]
video_path = sys.argv[1] if len(sys.argv) > 1 else "sample.mov"
job_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(".")
job_dir.mkdir(parents=True, exist_ok=True)

# 3. 매장 정보 로드 (store_info.json)
store_info_path = Path("store_info.json")
if store_info_path.exists():
    with open(store_info_path, "r", encoding="utf-8") as f:
        store_info = json.load(f)
else:
    print("ℹ️ store_info.json이 없어 기본 매장 정보를 사용합니다.")
    store_info = {
        "store_name": "테스트 카페",
        "location": "서울 성수동",
        "category": "카페",
        "mood": "트렌디한 감성",
        "signature_menu": [],
        "forbidden_words": []
    }

store_name = store_info.get("store_name", "매장")
print(f"🏪 매장 정보 로드 완료: {store_name} ({store_info.get('location', '')})")

# 4. 장면 추출 (작업 폴더 안의 scenes/에 저장)
scenes_dir = job_dir / "scenes"
scenes_dir.mkdir(parents=True, exist_ok=True)

for old_img in scenes_dir.glob("*.jpg"):
    old_img.unlink()

print(f"🎬 1단계: '{video_path}' 장면 추출 및 타임스탬프 계산 중...")
scene_list = detect(video_path, ContentDetector(threshold=27.0))
cap = cv2.VideoCapture(video_path)
fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
total_duration = total_frames / fps

scene_meta = []

if len(scene_list) == 0:
    print("ℹ️ 컷 전환이 없어 2초 간격으로 대표 이미지와 시간을 추출합니다.")
    step_sec = 2.0
    idx = 1
    t = 0.0
    while t < total_duration and idx <= 6:
        end_t = min(t + step_sec, total_duration)
        mid_frame = int(((t + end_t) / 2) * fps)
        cap.set(cv2.CAP_PROP_POS_FRAMES, mid_frame)
        ret, frame = cap.read()
        if not ret:
            break
        save_path = scenes_dir / f"scene_{idx:02d}.jpg"
        cv2.imwrite(str(save_path), frame)
        scene_meta.append({
            "path": save_path,
            "image": save_path.name,
            "start_sec": round(t, 2),
            "end_sec": round(end_t, 2),
        })
        t = end_t
        idx += 1
else:
    for i, (start_time, end_time) in enumerate(scene_list[:6], start=1):
        start_sec = round(start_time.seconds, 2)
        end_sec = round(end_time.seconds, 2)
        mid_frame = (start_time.frame_num + end_time.frame_num) // 2
        cap.set(cv2.CAP_PROP_POS_FRAMES, mid_frame)
        ret, frame = cap.read()
        if ret:
            save_path = scenes_dir / f"scene_{i:02d}.jpg"
            cv2.imwrite(str(save_path), frame)
            scene_meta.append({
                "path": save_path,
                "image": save_path.name,
                "start_sec": start_sec,
                "end_sec": end_sec,
            })

cap.release()
print(f"✅ 총 {len(scene_meta)}장 추출 완료!")

# 5. Claude API 전송
print(f"🤖 2단계: Claude API({len(scene_meta)}장) 분석 및 다국어 자막 생성 중...")
content_blocks = []
for idx, meta in enumerate(scene_meta, start=1):
    with open(meta["path"], "rb") as f:
        img_b64 = base64.standard_b64encode(f.read()).decode("utf-8")
    content_blocks.append({
        "type": "text",
        "text": f"[장면 {idx}: {meta['image']} ({meta['start_sec']}초 ~ {meta['end_sec']}초)]"
    })
    content_blocks.append({
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": img_b64,
        },
    })

menu_text = ", ".join(store_info.get("signature_menu", [])) or "없음"
forbidden_text = ", ".join(store_info.get("forbidden_words", [])) or "없음"

prompt = f"""
위 이미지들은 {store_info.get('location', '')} {store_info.get('category', '')} '{store_name}'에서 촬영된 세로 홍보 영상의 장면들입니다.

[매장 정보]
- 매장명: {store_name}
- 추구 분위기: {store_info.get('mood', '')}
- 대표 메뉴: {menu_text}
- 자막 금지어: {forbidden_text} (절대 사용 금지)

각 장면을 분석해서 아래 형식의 순수 JSON으로만 응답해 주세요. (다른 설명 문구 금지)

{{
  "store_name": "{store_name}",
  "overall_mood": "영상의 전체적인 분위기 한 줄 요약",
  "scenes": [
    {{
      "image": "scene_01.jpg",
      "description": "장면에 보이는 핵심 요소 설명",
      "recommended_caption_ko": "한국어 숏폼 자막",
      "recommended_caption_en": "English short-form caption",
      "recommended_caption_ja": "日本語のショート動画キャプション",
      "recommended_caption_zh": "中文短视频字幕"
    }}
  ]
}}
"""
content_blocks.append({"type": "text", "text": prompt})

response = client.messages.create(
    model="claude-sonnet-5-5",
    max_tokens=4000,
    messages=[{"role": "user", "content": content_blocks}],
)

result_text = next(block.text for block in response.content if block.type == "text").strip()
if result_text.startswith("```"):
    result_text = result_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

# 6. AI 응답에 실제 타임스탬프 병합 및 저장
parsed = json.loads(result_text)
meta_by_name = {m["image"]: m for m in scene_meta}
for idx, scene in enumerate(parsed.get("scenes", [])):
    meta = meta_by_name.get(scene.get("image")) or (scene_meta[idx] if idx < len(scene_meta) else None)
    if meta:
        scene["start_sec"] = meta["start_sec"]
        scene["end_sec"] = meta["end_sec"]

result_path = job_dir / "result.json"
with open(result_path, "w", encoding="utf-8") as f:
    json.dump(parsed, f, ensure_ascii=False, indent=2)

print(f"🎉 완료! '{result_path}' 저장됨")
