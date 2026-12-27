import json
import os
import subprocess
import uuid
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

app = Flask(__name__)
# 모든 프론트엔드 도메인에서의 API 요청 허용 (배포 후 필요 시 Vercel 주소로 제한 가능)
CORS(app)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
JOBS_DIR = os.path.join(BASE_DIR, "jobs")
MAKE_SCRIPT = os.path.join(
    BASE_DIR, "skill_extracted", "matjip-bold-shortform", "scripts", "make.py"
)
os.makedirs(JOBS_DIR, exist_ok=True)


def build_directive(info, video_files, output_name):
    region = info["region"]
    region_en = info["region_en"] or region
    store_name = info["store_name"]
    category = info["category"]
    station = info["station_info"]
    sig_menu = info["signature_menu"]

    top_box = f"{station}, {category}" if station else f"{region} {category}"

    points_raw = [p for p in info["points"] if p]
    reviews_raw = [r for r in info["reviews"] if r]

    scenes = []
    idx = 0

    def next_video():
        nonlocal idx
        v = video_files[idx % len(video_files)]
        idx += 1
        return v

    # 1. 위치 오프닝 (역 정보가 있을 때)
    if station:
        scenes.append({
            "역할": "위치 오프닝",
            "영상": next_video(),
            "시작": 0,
            "방식": "고정",
            "확대": 1.1,
            "중심": [0.5, 0.5],
            "자막": [
                [station[:12], 1.1],
                [f"도착하는 {category}집", 1.1],
            ],
        })

    # 2. 사장님 강조 포인트들
    for i, pt in enumerate(points_raw, start=1):
        scenes.append({
            "역할": f"포인트 {i}",
            "영상": next_video(),
            "시작": 0,
            "방식": "고정",
            "확대": 1.1,
            "중심": [0.5, 0.5],
            "자막": [
                [pt[:12], 1.2],
            ],
        })

    # 3. 손님 감상평 (있을 때만)
    for i, rv in enumerate(reviews_raw[:2], start=1):
        scenes.append({
            "역할": f"손님 감상평 {i}",
            "사용": True,
            "감상평_번호": i,
            "영상": next_video(),
            "시작": 0,
            "방식": "고정",
            "확대": 1.1,
            "중심": [0.5, 0.5],
            "자막": [
                ["먹어본 손님 말로는", 1.0],
                [f"“{rv[:10]}”", 1.2],
            ],
        })

    # 4. 가장 밀고 싶은 메뉴 (킥)
    if sig_menu:
        scenes.append({
            "역할": "킥 뜸들이기",
            "영상": next_video(),
            "시작": 0,
            "방식": "고정",
            "확대": 1.1,
            "중심": [0.5, 0.5],
            "자막": [
                ["근데 이 집 킥은", 1.1],
                [sig_menu[:12], 1.2],
            ],
        })

    return {
        "지시서": f"맛집 숏폼 편집 지시서 - {store_name}",
        "입력": {
            "가게이름": store_name,
            "지역": region,
            "지역_영문": region_en,
            "업종": category,
            "사장님_포인트": [{"내용": p, "사실확인": False} for p in points_raw],
            "손님_감상평": reviews_raw,
            "가장_밀고_싶은_메뉴": sig_menu,
            "가까운_역": station,
            "영상_폴더": "영상",
        },
        "상단": {
            "제목": region_en,
            "박스": top_box,
        },
        "스타일": {
            "설명문구_크기": 68,
        },
        "장면": scenes,
        "클로징": {
            "영상": video_files[-1],
            "시작": 0,
            "초": 2.0,
            "방식": "고정",
            "확대": 1.1,
            "중심": [0.5, 0.5],
            "문구": "꼭 다녀오세요",
            "가게이름": f"{region} <{store_name}>",
        },
        "소리": {
            "배경음악": info["use_bgm"],
            "지글지글": info["use_sizzle"],
        },
        "출력": output_name,
    }


@app.route("/", methods=["GET"])
def health():
    return jsonify({"status": "ok", "message": "seoulaim backend is running"})


@app.route("/create", methods=["POST"])
def create():
    job_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    job_dir = os.path.join(JOBS_DIR, job_id)
    video_dir = os.path.join(job_dir, "영상")
    os.makedirs(video_dir, exist_ok=True)

    saved_videos = []
    for f in request.files.getlist("videos"):
        if f and f.filename:
            safe_name = os.path.basename(f.filename)
            f.save(os.path.join(video_dir, safe_name))
            saved_videos.append(safe_name)

    if not saved_videos:
        return jsonify({"error": "업로드된 영상 파일이 없습니다."}), 400

    info = {
        "store_name": request.form.get("store_name", "").strip(),
        "region": request.form.get("region", "").strip(),
        "region_en": request.form.get("region_en", "").strip(),
        "category": request.form.get("category", "").strip(),
        "points": [
            request.form.get("point1", "").strip(),
            request.form.get("point2", "").strip(),
            request.form.get("point3", "").strip(),
        ],
        "reviews": [
            request.form.get("review1", "").strip(),
            request.form.get("review2", "").strip(),
            request.form.get("review3", "").strip(),
        ],
        "signature_menu": request.form.get("signature_menu", "").strip(),
        "station_info": request.form.get("station_info", "").strip(),
        "use_bgm": request.form.get("use_bgm", "true").lower() == "true",
        "use_sizzle": request.form.get("use_sizzle", "true").lower() == "true",
    }

    run_check_only = request.form.get("run_check_only", "false").lower() == "true"
    output_name = f"{info['store_name'] or 'result'}_숏폼.mp4"

    with open(os.path.join(job_dir, "store_info.json"), "w", encoding="utf-8") as fp:
        json.dump(info, fp, ensure_ascii=False, indent=2)

    directive = build_directive(info, saved_videos, output_name)
    directive_path = os.path.join(job_dir, "directive.json")
    with open(directive_path, "w", encoding="utf-8") as fp:
        json.dump(directive, fp, ensure_ascii=False, indent=2)

    cmd = ["python3", MAKE_SCRIPT, directive_path]
    if run_check_only:
        cmd.append("--check")

    proc = subprocess.run(cmd, cwd=job_dir, capture_output=True, text=True)
    log = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    output_path = os.path.join(job_dir, output_name)
    video_exists = os.path.exists(output_path)

    return jsonify({
        "job_id": job_id,
        "success": proc.returncode == 0,
        "log": log.strip(),
        "video_exists": video_exists,
        "video_url": f"/jobs/{job_id}/{output_name}" if video_exists else None,
        "directive_url": f"/jobs/{job_id}/directive.json",
    })


@app.route("/jobs/<job_id>/<path:filename>")
def serve_job_file(job_id, filename):
    return send_from_directory(os.path.join(JOBS_DIR, job_id), filename)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=True)
