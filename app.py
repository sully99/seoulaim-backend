import json
import os
import subprocess
import uuid
from datetime import datetime
from flask import Flask, request, render_template_string, send_from_directory, redirect, url_for

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
JOBS_DIR = os.path.join(BASE_DIR, "jobs")
MAKE_SCRIPT = os.path.join(
    BASE_DIR, "skill_extracted", "matjip-bold-shortform", "scripts", "make.py"
)
os.makedirs(JOBS_DIR, exist_ok=True)

HTML_TEMPLATE = """
<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <title>맛집 숏폼 자동 제작기 (seoulaim-mvp)</title>
  <style>
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Noto Sans KR", sans-serif;
      max-width: 720px;
      margin: 40px auto;
      padding: 0 20px 60px;
      background: #f7f7f9;
      color: #222;
      line-height: 1.5;
    }
    h1 { font-size: 24px; margin-bottom: 6px; }
    .sub { color: #666; font-size: 14px; margin-bottom: 24px; }
    form {
      background: #fff;
      padding: 24px;
      border-radius: 12px;
      box-shadow: 0 2px 10px rgba(0,0,0,0.06);
    }
    label {
      display: block;
      font-weight: 600;
      margin-top: 16px;
      margin-bottom: 6px;
      font-size: 14px;
    }
    input[type="text"], textarea, input[type="file"] {
      width: 100%;
      box-sizing: border-box;
      padding: 10px 12px;
      border: 1px solid #d4d4d8;
      border-radius: 8px;
      font-size: 14px;
    }
    .row { display: flex; gap: 10px; }
    .row > div { flex: 1; }
    .stack input { margin-bottom: 8px; }
    .hint { font-size: 12px; color: #71717a; margin-top: 4px; }
    .checks { display: flex; gap: 20px; margin-top: 12px; font-size: 14px; }
    .checks label { display: inline-flex; align-items: center; gap: 6px; font-weight: 500; margin: 0; }
    button {
      margin-top: 24px;
      width: 100%;
      padding: 14px;
      background: #18181b;
      color: #fff;
      border: none;
      border-radius: 8px;
      font-size: 15px;
      font-weight: 600;
      cursor: pointer;
    }
    button:hover { background: #333; }
    .result-box {
      margin-top: 24px;
      background: #fff;
      padding: 20px;
      border-radius: 12px;
      box-shadow: 0 2px 10px rgba(0,0,0,0.06);
    }
    pre {
      background: #18181b;
      color: #e4e4e7;
      padding: 14px;
      border-radius: 8px;
      overflow-x: auto;
      font-size: 13px;
    }
    video { width: 100%; max-width: 360px; border-radius: 10px; margin-top: 12px; }
    a.dl {
      display: inline-block;
      margin-top: 10px;
      margin-right: 10px;
      padding: 8px 14px;
      background: #2563eb;
      color: #fff;
      border-radius: 6px;
      text-decoration: none;
      font-size: 13px;
    }
  </style>
</head>
<body>
  <h1>맛집 숏폼 자동 제작기</h1>
  <div class="sub">가게 정보와 영상을 올리면 matjip-bold-shortform 지시서를 생성하고 make.py로 영상을 만듭니다.</div>

  <form method="post" action="/create" enctype="multipart/form-data">
    <div class="row">
      <div>
        <label>가게 이름 *</label>
        <input type="text" name="store_name" placeholder="예: 진성한우곱창" required>
      </div>
      <div>
        <label>업종 *</label>
        <input type="text" name="category" placeholder="예: 한우곱창" required>
      </div>
    </div>

    <div class="row">
      <div>
        <label>지역 (한글) *</label>
        <input type="text" name="region" placeholder="예: 신당" required>
      </div>
      <div>
        <label>지역 (영문 로마자)</label>
        <input type="text" name="region_en" placeholder="예: Sindang">
      </div>
    </div>

    <label>사장님 강조 포인트 ① ② ③ *</label>
    <div class="stack">
      <input type="text" name="point1" placeholder="포인트 ① (예: 곱이 꽉 찬 신선한 한우곱창)" required>
      <input type="text" name="point2" placeholder="포인트 ② (예: 미나리랑 절임마늘 넣은 미절마 소스)">
      <input type="text" name="point3" placeholder="포인트 ③ (예: 세척을 깨끗하게 해서 잡내가 없음)">
    </div>

    <label>손님 감상평 (들은 그대로, 선택) ① ② ③</label>
    <div class="stack">
      <input type="text" name="review1" placeholder="감상평 ① (예: 곱창 못 먹는데 여기 건 먹었어요)">
      <input type="text" name="review2" placeholder="감상평 ②">
      <input type="text" name="review3" placeholder="감상평 ③">
    </div>
    <div class="hint">비워두면 감상평 장면은 자동으로 제외(사용: false)됩니다.</div>

    <label>가장 밀고 싶은 메뉴</label>
    <input type="text" name="signature_menu" placeholder="예: 깍두기절임마늘 양밥">

    <label>가까운 역 출구와 걸리는 시간 (장점일 때만)</label>
    <input type="text" name="station_info" placeholder="예: 신당역 7번 출구에서 걸어서 10초">

    <label>가게 영상 업로드 (여러 개 선택 가능) *</label>
    <input type="file" name="videos" accept="video/*" multiple required>
    <div class="hint">선택한 순서대로 장면(오프닝/포인트/메뉴/클로징)에 매핑됩니다.</div>

    <div class="checks">
      <label><input type="checkbox" name="use_bgm" checked> 배경음악 켜기</label>
      <label><input type="checkbox" name="use_sizzle" checked> 지글지글 소리 켜기 (구이집)</label>
      <label><input type="checkbox" name="run_check_only" checked> 점검(--check)만 먼저 실행</label>
    </div>

    <button type="submit">지시서 생성 및 실행</button>
  </form>

  {% if job_id %}
  <div class="result-box">
    <h3>작업 완료: {{ job_id }}</h3>
    <div>
      <a class="dl" href="/jobs/{{ job_id }}/directive.json" download>directive.json 다운로드</a>
      <a class="dl" href="/jobs/{{ job_id }}/store_info.json" download>store_info.json 다운로드</a>
      {% if video_exists %}
      <a class="dl" href="/jobs/{{ job_id }}/{{ output_name }}" download>완성 영상 다운로드</a>
      {% endif %}
    </div>
    <p><strong>실행 로그:</strong></p>
    <pre>{{ log }}</pre>
    {% if video_exists %}
    <video controls src="/jobs/{{ job_id }}/{{ output_name }}"></video>
    {% endif %}
  </div>
  {% endif %}
</body>
</html>
"""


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
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/create", methods=["POST"])
def create():
    job_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    job_dir = os.path.join(JOBS_DIR, job_id)
    video_dir = os.path.join(job_dir, "영상")
    os.makedirs(video_dir, exist_ok=True)

    # 업로드된 영상 저장
    saved_videos = []
    for f in request.files.getlist("videos"):
        if f and f.filename:
            safe_name = os.path.basename(f.filename)
            f.save(os.path.join(video_dir, safe_name))
            saved_videos.append(safe_name)

    if not saved_videos:
        return "업로드된 영상 파일이 없습니다.", 400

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
        "use_bgm": "use_bgm" in request.form,
        "use_sizzle": "use_sizzle" in request.form,
    }

    run_check_only = "run_check_only" in request.form
    output_name = f"{info['store_name']}_숏폼.mp4"

    # store_info.json 저장
    with open(os.path.join(job_dir, "store_info.json"), "w", encoding="utf-8") as fp:
        json.dump(info, fp, ensure_ascii=False, indent=2)

    # directive.json 생성 및 저장
    directive = build_directive(info, saved_videos, output_name)
    directive_path = os.path.join(job_dir, "directive.json")
    with open(directive_path, "w", encoding="utf-8") as fp:
        json.dump(directive, fp, ensure_ascii=False, indent=2)

    # make.py 실행
    cmd = ["python3", MAKE_SCRIPT, directive_path]
    if run_check_only:
        cmd.append("--check")

    proc = subprocess.run(cmd, cwd=job_dir, capture_output=True, text=True)
    log = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    output_path = os.path.join(job_dir, output_name)

    return render_template_string(
        HTML_TEMPLATE,
        job_id=job_id,
        log=log.strip() or "(출력 없음)",
        video_exists=os.path.exists(output_path),
        output_name=output_name,
    )


@app.route("/jobs/<job_id>/<path:filename>")
def serve_job_file(job_id, filename):
    return send_from_directory(os.path.join(JOBS_DIR, job_id), filename)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001, debug=True)
