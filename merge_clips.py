import subprocess
from pathlib import Path

def merge_videos(clip_paths, out_path="merged_input.mp4", max_clip_sec=2.5, w=1080, h=1920):
    """
    여러 개의 영상 경로 리스트(clip_paths)를 받아
    각 영상의 핵심 구간을 잘라 1080x1920 세로 영상 하나로 합칩니다.
    """
    valid_paths = [Path(p) for p in clip_paths if Path(p).exists()]
    if not valid_paths:
        raise FileNotFoundError("❌ 합칠 수 있는 유효한 영상 파일이 없습니다.")

    # 영상이 1개만 들어오면 굳이 병합하지 않고 그대로 반환
    if len(valid_paths) == 1:
        print(f"ℹ️ 영상이 1개뿐이라 병합을 건너뜁니다: {valid_paths[0].name}")
        return str(valid_paths[0])

    print(f"🎬 총 {len(valid_paths)}개의 영상을 하나로 병합 중...")

    inputs = []
    filter_parts = []
    concat_inputs = ""

    for idx, clip in enumerate(valid_paths):
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(clip)],
            capture_output=True, text=True, check=True
        )
        dur = float(probe.stdout.strip())

        # 긴 영상(예: 40초)은 중간 지점부터 max_clip_sec만큼, 짧은 영상은 전체 사용
        if dur <= max_clip_sec:
            start_t, use_dur = 0.0, dur
        else:
            start_t = max(0.0, (dur - max_clip_sec) / 2)
            use_dur = max_clip_sec

        print(f"   [{idx+1}] {clip.name} (원본 {dur:.1f}초 -> {start_t:.1f}초부터 {use_dur:.1f}초 사용)")

        inputs.extend(["-ss", f"{start_t:.2f}", "-t", f"{use_dur:.2f}", "-i", str(clip)])
        filter_parts.append(
            f"[{idx}:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},fps=30,setsar=1[v{idx}]"
        )
        concat_inputs += f"[v{idx}]"

    filter_parts.append(f"{concat_inputs}concat=n={len(valid_paths)}:v=1:a=0[outv]")
    filter_complex = ";".join(filter_parts)

    cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        out_path
    ]
    subprocess.run(cmd, check=True)
    print(f"✅ 병합 완료: {out_path}")
    return out_path
