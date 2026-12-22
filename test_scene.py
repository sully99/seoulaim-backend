import os
import cv2
from scenedetect import detect, ContentDetector

# 1. 분석할 영상 파일과 사진을 저장할 폴더 이름
VIDEO_PATH = "sample.mov"
OUTPUT_DIR = "scenes"

# scenes 폴더가 없으면 자동으로 새로 만들기
os.makedirs(OUTPUT_DIR, exist_ok=True)

print(f"🎬 '{VIDEO_PATH}' 장면 분석을 시작합니다...")

# 2. 영상에서 장면이 바뀌는 구간(시작, 끝) 자동 감지
# threshold 숫자가 낮을수록 장면 변화를 더 민감하게 쪼개고, 높을수록 크게 쪼갭니다 (기본 27.0)
scene_list = detect(VIDEO_PATH, ContentDetector(threshold=27.0))

print(f"✅ 총 {len(scene_list)}개의 장면이 감지되었습니다.")

# 3. 감지된 장면이 1개도 없을 때(컷 전환 없는 원테이크 영상)를 대비한 안전장치
cap = cv2.VideoCapture(VIDEO_PATH)
if len(scene_list) == 0:
    print("ℹ️ 컷 전환이 없어 2초 간격으로 대표 이미지를 추출합니다.")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    step = int(fps * 2)  # 2초 간격

    count = 1
    for frame_idx in range(0, total_frames, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ret, frame = cap.read()
        if not ret:
            break
        save_path = os.path.join(OUTPUT_DIR, f"scene_{count:02d}.jpg")
        cv2.imwrite(save_path, frame)
        print(f"  - 저장됨: {save_path}")
        count += 1
else:
    # 4. 각 장면의 가운데 프레임(가장 흔들림 적은 대표 순간)을 jpg로 저장
    for i, (start_time, end_time) in enumerate(scene_list, start=1):
        start_frame = start_time.get_frames()
        end_frame = end_time.get_frames()
        mid_frame = (start_frame + end_frame) // 2

        cap.set(cv2.CAP_PROP_POS_FRAMES, mid_frame)
        ret, frame = cap.read()
        if ret:
            save_path = os.path.join(OUTPUT_DIR, f"scene_{i:02d}.jpg")
            cv2.imwrite(save_path, frame)
            print(f"  - 장면 {i} ({start_time.get_timecode()} ~ {end_time.get_timecode()}) -> 저장됨: {save_path}")

cap.release()
print("🎉 작업 완료! 왼쪽 탐색기의 'scenes' 폴더를 열어 확인해 보세요.")
