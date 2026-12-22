import os
import base64
from pathlib import Path
from dotenv import load_dotenv
from anthropic import Anthropic

# 1. .env 파일에서 ANTHROPIC_API_KEY 불러오기
load_dotenv()
api_key = os.getenv("ANTHROPIC_API_KEY")

if not api_key:
    raise ValueError("❌ .env 파일에서 ANTHROPIC_API_KEY를 찾을 수 없습니다.")

client = Anthropic(api_key=api_key)

# 2. scenes/ 폴더 안의 이미지 파일들 불러오기 (최대 6장만 테스트 전송해 비용 절약)
scenes_dir = Path("scenes")
image_paths = sorted(scenes_dir.glob("*.jpg"))[:6]

if not image_paths:
    raise ValueError("❌ scenes/ 폴더에 jpg 이미지가 없습니다. test_scene.py를 먼저 실행해 주세요.")

print(f"📸 총 {len(image_paths)}장의 장면 이미지를 Claude API로 전송합니다...")

# 3. 이미지를 Claude가 읽을 수 있는 base64 형식으로 변환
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

# 4. 임시 매장 정보 + JSON 출력 지시 프롬프트 추가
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

# 5. Claude API 호출 (max_tokens를 4000으로 늘려 잘림 방지)
response = client.messages.create(
    model="claude-sonnet-5-5",
    max_tokens=4000,
    messages=[{"role": "user", "content": content_blocks}],
)

result_text = response.content[0].text.strip()

# 6. result.json 파일로 저장하기
# (혹시 응답 앞뒤에 ```json ... ``` 코드블록 표시가 붙어오면 제거)
if result_text.startswith("```"):
    result_text = result_text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

with open("result.json", "w", encoding="utf-8") as f:
    f.write(result_text)

print("\n✅ Claude API 응답 결과:\n")
print(result_text)
print("\n💾 저장 완료: result.json")
