import sys
import subprocess
from pathlib import Path

def main():
    # 1. 입력 영상 경로 (명령어 뒤에 안 적으면 기본값 sample.mov)
    video_path = sys.argv[1] if len(sys.argv) > 1 else "sample.mov"

    if not Path(video_path).exists():
        print(f"❌ 영상 파일을 찾을 수 없습니다: {video_path}")
        sys.exit(1)

    print(f"🚀 전체 파이프라인 시작: '{video_path}'")

    # 2. analyze.py 실행 (장면 추출 -> Claude 분석 -> result.json 저장)
    print("\n--- [1/2] 영상 분석 및 다국어 자막 생성 (analyze.py) ---")
    subprocess.run([sys.executable, "analyze.py", video_path], check=True)

    # 3. render.py 실행 (result.json -> output.mp4 렌더링)
    print("\n--- [2/2] 자막 합성 및 영상 렌더링 (render.py) ---")
    subprocess.run([sys.executable, "render.py"], check=True)

    print("\n🎉 전체 파이프라인 완료! 'output.mp4'가 생성되었습니다.")

if __name__ == "__main__":
    main()