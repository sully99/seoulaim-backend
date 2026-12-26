import sys
import uuid
import subprocess
from datetime import datetime
from pathlib import Path
from merge_clips import merge_videos

def main():
    args = sys.argv[1:]
    lang_arg = "ko"

    if "--lang" in args:
        idx = args.index("--lang")
        if idx + 1 < len(args):
            lang_arg = args[idx + 1].lower()
            del args[idx:idx + 2]

    video_paths = args if args else ["sample.mov"]
    for vp in video_paths:
        if not Path(vp).exists():
            print(f"❌ 영상 파일을 찾을 수 없습니다: {vp}")
            sys.exit(1)

    target_langs = ["ko", "en", "ja", "zh"] if lang_arg == "all" else [lang_arg]

    # 고유 작업 ID 및 격리 폴더 생성 (예: jobs/20261226_233700_a1b2)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_id = f"{timestamp}_{uuid.uuid4().hex[:4]}"
    job_dir = Path("jobs") / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    print(f"🚀 전체 파이프라인 시작 | Job ID: {job_id}")
    print(f"   - 작업 폴더: {job_dir}")
    print(f"   - 입력 영상: {len(video_paths)}개 | 언어: {', '.join(l.upper() for l in target_langs)}")

    # [1/3] 영상 여러 개면 작업 폴더 안에 merged_input.mp4로 병합
    print("\n--- [1/3] 영상 병합 및 규격 통일 (merge_clips.py) ---")
    merged_path = str(job_dir / "merged_input.mp4")
    target_video = merge_videos(video_paths, out_path=merged_path)

    # [2/3] analyze.py 실행 (작업 폴더 안에 scenes/, result.json 저장)
    print("\n--- [2/3] 영상 분석 및 다국어 자막 생성 (analyze.py) ---")
    subprocess.run([sys.executable, "analyze.py", target_video, str(job_dir)], check=True)

    # [3/3] render.py 실행 (선택된 언어만큼 작업 폴더 안에 output_{lang}.mp4 저장)
    print("\n--- [3/3] 자막 합성 및 영상 렌더링 (render.py) ---")
    for lang in target_langs:
        subprocess.run([sys.executable, "render.py", lang, target_video, str(job_dir)], check=True)

    print(f"\n🎉 전체 파이프라인 완료! 결과물 위치: {job_dir}/")

if __name__ == "__main__":
    main()
