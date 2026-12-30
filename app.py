import json
import os
import re
import subprocess
import threading
import uuid
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from common import WORK_LOCK, InputError, clean, save_status, save_videos
from internal import internal, keep_awake, read_status, render
import kakao
import mail
from visits import visits

app = Flask(__name__)
# 모든 프론트엔드 도메인에서의 API 요청 허용 (배포 후 필요 시 Vercel 주소로 제한 가능)
CORS(app)
app.register_blueprint(internal)
app.register_blueprint(kakao.kakao)
app.register_blueprint(visits)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
JOBS_DIR = os.path.join(BASE_DIR, "jobs")
MAKE_SCRIPT = os.path.join(
    BASE_DIR, "skill_extracted", "matjip-bold-shortform", "scripts", "make.py"
)
os.makedirs(JOBS_DIR, exist_ok=True)


CAPTION_MAX = 12        # 자막 한 조각의 최대 글자 수
PIECES_PER_SCENE = 3    # 장면 하나에 넣는 자막 조각 수
REVISIT = "또 올래요"   # 업로드 화면의 선택지 중 이것만 명사가 아니라 손님의 말이다


def split_caption(text):
    """띄어쓰기 자리에서 끊어 CAPTION_MAX자 이하 조각으로 나눈다. 뜻이 바뀌지 않게 잘라 버리는 글자는 없다."""
    pieces = []
    for word in text.split():
        if pieces and len(pieces[-1]) + 1 + len(word) <= CAPTION_MAX:
            pieces[-1] += " " + word
        else:
            pieces += [word[i:i + CAPTION_MAX] for i in range(0, len(word), CAPTION_MAX)]
    return pieces


def parse_feelings(raw):
    """업로드 화면이 보내는 JSON 배열 문자열을 읽는다. 예: ["맛", "분위기"]"""
    try:
        values = json.loads(raw or "[]")
    except ValueError:
        values = None
    if not isinstance(values, list):
        raise InputError("좋았던 점(feelings) 형식이 올바르지 않습니다.")
    return [v for v in (clean(v) for v in values) if v]


def build_directive(info, video_files, output_name):
    """video_files: [(파일 이름, 길이 초), ...]"""
    region = info["region"]
    region_en = info["region_en"] or (region if region.isascii() else "")  # 제목 글꼴은 영문 전용
    store_name = info["store_name"]
    category = info["category"]
    station = info["station_info"]
    sig_menu = info["signature_menu"]

    top_box = f"{station}, {category}" if station else f"{region} {category}"

    points_raw = [p for p in info["points"] if p]
    reviews_raw = [r for r in info["reviews"] if r][:2]

    scenes = []

    def add_scene(role, captions, **extra):
        name, length = video_files[len(scenes) % len(video_files)]
        scenes.append({
            "역할": role,
            **extra,
            "영상": name,
            "시작": 0,
            # 자막보다 짧은 영상은 영상 끝까지만 쓴다. make.py가 자막 시간에 맞춰 늘린다.
            "끝": round(min(length, sum(sec for _, sec in captions)), 3),
            "방식": "고정",
            "확대": 1.1,
            "중심": [0.5, 0.5],
            "자막": captions,
        })

    # 1. 위치 오프닝 (역 정보가 있을 때)
    if station:
        add_scene("위치 오프닝", [[c, 1.1] for c in split_caption(station) + [f"도착하는 {category or '맛'}집"]])

    # 2. 사장님 강조 포인트들
    for i, pt in enumerate(points_raw, start=1):
        add_scene(f"포인트 {i}", [[c, 1.2] for c in split_caption(pt)])

    # 3. 손님이 고른 좋았던 점 (있을 때만)
    likes = [f for f in info["feelings"] if f != REVISIT]
    if likes:
        add_scene("손님이 고른 점", [[c, 1.1] for c in ["먹어본 손님이 꼽은 건"] + split_caption(", ".join(likes))])
    if REVISIT in info["feelings"]:
        add_scene("손님이 고른 점", [["먹어본 손님 말로는", 1.0], [f"“{REVISIT}”", 1.2]])

    # 4. 손님 감상평 (있을 때만). 길면 여러 장면으로 나눠 원문을 모두 보여준다.
    for i, rv in enumerate(reviews_raw, start=1):
        pieces = split_caption(rv)
        pieces[0] = "“" + pieces[0]
        pieces[-1] += "”"
        captions = [["먹어본 손님 말로는", 1.0]] + [[c, 1.2] for c in pieces]
        for k in range(0, len(captions), PIECES_PER_SCENE):
            add_scene(f"손님 감상평 {i}", captions[k:k + PIECES_PER_SCENE], 감상평_번호=i)

    # 5. 가장 밀고 싶은 메뉴 (킥)
    if sig_menu:
        add_scene("킥 뜸들이기", [["근데 이 집 킥은", 1.1]] + [[c, 1.2] for c in split_caption(sig_menu)])

    if not scenes:
        raise InputError("자막으로 만들 내용이 없습니다. 가게 소개, 좋았던 점, 감상 중 하나는 필요합니다.")

    closing_video, closing_length = video_files[-1]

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
            "박스": top_box.strip(),
        },
        "스타일": {
            "설명문구_크기": 68,
        },
        "장면": scenes,
        "클로징": {
            "영상": closing_video,
            "시작": 0,
            "끝": round(min(closing_length, 2.0), 3),
            "초": 2.0,
            "방식": "고정",
            "확대": 1.1,
            "중심": [0.5, 0.5],
            "문구": "꼭 다녀오세요",
            "가게이름": f"{region} <{store_name}>".strip(),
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


def failure(message, status, **extra):
    return jsonify({"success": False, "error": message, **extra}), status


def make_and_notify(job_id, store_name, notify, to, language):
    """영상을 만들고, 완성되면 로그인한 방법(notify)대로 카카오톡이나 이메일로 알린다. to는 카카오 로그인 값이나 이메일 주소.
    알림이 실패해도 완성된 영상은 그대로다."""
    render(os.path.join(JOBS_DIR, job_id), ["ko"], app.logger)
    try:
        if notify and read_status(JOBS_DIR, job_id, "render")["state"] == "done":
            {"kakao": kakao, "email": mail}[notify].send_done(to, job_id, store_name, language)
    except Exception as e:
        app.logger.error("완성 알림 실패 %s(%s): %s %s", job_id, notify, type(e).__name__, e)


@app.route("/create", methods=["POST"])
def create():
    """영상과 가게 정보, 손님 감상을 받아 숏폼을 만든다.

    videos (필수, 여러 개), store_name (필수), region, region_en, category, station_info,
    signature_menu, point1~3, feelings (JSON 배열), review 또는 review1~3
    background=1이면 영상을 뒤에서 만들고 바로 202 {"success": true, "job_id", "notify"}를 돌려준다.
    상태는 GET /create/<job_id>. session(카카오 로그인 값)이나 email을 함께 보내면 완성됐을 때 language로 알린다.
    notify는 알릴 방법이다: "kakao", "email", 알릴 수 없으면 "".
    실패하면 4xx/5xx와 {"success": false, "error": "사용자에게 보여 줄 문장"}을 돌려준다.
    """
    form = request.form
    field = lambda name: clean(form.get(name))

    uploads = [f for f in request.files.getlist("videos") if f and f.filename]
    if not uploads:
        return failure("업로드된 영상 파일이 없습니다.", 400)
    if not field("store_name"):
        return failure("가게 이름(store_name)이 없습니다.", 400)
    try:
        feelings = parse_feelings(form.get("feelings"))
    except InputError as e:
        return failure(str(e), 400)

    job_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex     # 결과 링크를 짐작해서 열 수 없게 길게 쓴다
    job_dir = os.path.join(JOBS_DIR, job_id)
    video_dir = os.path.join(job_dir, "영상")
    os.makedirs(video_dir, exist_ok=True)

    try:
        saved_videos = save_videos(uploads, video_dir)
    except InputError as e:
        return failure(str(e), 400, job_id=job_id)

    info = {
        "store_name": field("store_name"),
        "region": field("region"),
        "region_en": field("region_en"),
        "category": field("category"),
        "points": [field(f"point{i}") for i in (1, 2, 3)],
        "feelings": feelings,
        "reviews": [field(name) for name in ("review", "review1", "review2", "review3")],
        "signature_menu": field("signature_menu"),
        "station_info": field("station_info"),
        "use_bgm": form.get("use_bgm", "true").lower() == "true",
        "use_sizzle": form.get("use_sizzle", "true").lower() == "true",
    }

    run_check_only = form.get("run_check_only", "false").lower() == "true"
    file_name = re.sub(r'[\\/:*?"<>|]', "_", info["store_name"])
    output_name = f"{file_name}_숏폼.mp4"

    with open(os.path.join(job_dir, "store_info.json"), "w", encoding="utf-8") as fp:
        json.dump(info, fp, ensure_ascii=False, indent=2)

    try:
        directive = build_directive(info, saved_videos, output_name)
    except InputError as e:
        return failure(str(e), 400, job_id=job_id)
    directive_path = os.path.join(job_dir, "directive.json")
    with open(directive_path, "w", encoding="utf-8") as fp:
        json.dump(directive, fp, ensure_ascii=False, indent=2)

    if form.get("background") == "1" and not run_check_only:
        save_status(job_dir, "render", state="running", step="앞선 작업을 기다리는 중")
        keep_awake()
        # 로그인 값과 이메일은 누구나 볼 수 있는 작업 폴더에 쓰지 않고 넘겨만 준다
        session, email = form.get("session", "").strip(), form.get("email", "").strip()
        notify, to = ("kakao", session) if kakao.logged_in(session) else ("email", email) if mail.can_send(email) else ("", "")
        threading.Thread(target=make_and_notify, args=(job_id, info["store_name"], notify, to, form.get("language", "ko")),
                         daemon=True).start()
        return jsonify({"success": True, "job_id": job_id, "notify": notify}), 202

    cmd = ["python3", MAKE_SCRIPT, directive_path]
    if run_check_only:
        cmd.append("--check")

    with WORK_LOCK:
        proc = subprocess.run(cmd, cwd=job_dir, capture_output=True, text=True)
    log = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
    video_exists = os.path.exists(os.path.join(job_dir, output_name))
    directive_url = f"/jobs/{job_id}/directive.json"

    if proc.returncode != 0 or not (video_exists or run_check_only):
        app.logger.error("영상 제작 실패 %s\n%s", job_id, log)
        return failure("영상을 만들지 못했습니다. 잠시 후 다시 시도해 주세요.", 500,
                       job_id=job_id, log=log, directive_url=directive_url)

    return jsonify({
        "job_id": job_id,
        "success": True,
        "log": log,
        "captions": [text for scene in directive["장면"] for text, _ in scene["자막"]],
        "video_exists": video_exists,
        "video_url": f"/jobs/{job_id}/{output_name}" if video_exists else None,
        "directive_url": directive_url,
    })


@app.get("/create/<job_id>")
def create_status(job_id):
    """{"state": "running" | "done" | "failed" | "gone"}. 끝났으면 captions와 video_url도 준다."""
    data = read_status(JOBS_DIR, job_id, "render") if re.fullmatch(r"\w+", job_id) else None
    if not data:
        return jsonify({"state": "gone"}), 404     # 없는 작업이거나, 서버가 다시 켜지면서 지워진 작업
    if data["state"] != "done":
        return jsonify({"state": data["state"]})     # 자세한 이유는 서버 로그에 있다
    with open(os.path.join(JOBS_DIR, job_id, "directive.json"), encoding="utf-8") as fp:
        directive = json.load(fp)
    return jsonify({
        "state": "done",
        "captions": [text for scene in directive["장면"] for text, _ in scene["자막"]],
        "video_url": f"/jobs/{job_id}/{directive['출력']}",
    })


@app.route("/jobs/<job_id>/<path:filename>")
def serve_job_file(job_id, filename):
    return send_from_directory(os.path.join(JOBS_DIR, job_id), filename, as_attachment="download" in request.args)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=True)
