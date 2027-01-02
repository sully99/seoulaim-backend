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
from internal import internal, keep_awake, read_status, render, run, stores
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
MAX_UPLOADS = 5         # 업로드 화면과 같은 개수
REVIEW_MAX = 100        # 업로드 화면과 같은 글자 수
TODAY = {"date": None, "count": 0}
TODAY_LOCK = threading.Lock()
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


def takes_today():
    """오늘 손님 영상을 하나 더 만들어도 되는지. 누구나 여는 화면이라 Claude 요금이 한없이 나가지 않게 막는다."""
    today = datetime.now().date()
    with TODAY_LOCK:
        if TODAY["date"] != today:
            TODAY.update(date=today, count=0)
        if TODAY["count"] >= int(os.environ.get("DAILY_VIDEOS", "50")):
            return False
        TODAY["count"] += 1
        return True


def create_with_engine(uploads, store_id, feelings, review):
    """업로드 화면의 영상을 팀 내부용과 같은 엔진으로 만든다. 자막은 한국어만 쓴다."""
    store = stores().get(store_id)
    if not store:
        return failure("등록되지 않은 가게입니다.", 400)
    if len(uploads) > MAX_UPLOADS:
        return failure(f"영상은 {MAX_UPLOADS}개까지 올릴 수 있습니다.", 400)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        app.logger.error("ANTHROPIC_API_KEY가 없어 손님 영상을 만들지 못합니다.")
        return failure("지금은 영상을 만들 수 없습니다. 잠시 후 다시 시도해 주세요.", 503)
    job_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex     # 결과 링크를 짐작해서 열 수 없게 길게 쓴다
    job_dir = os.path.join(JOBS_DIR, job_id)
    os.makedirs(os.path.join(job_dir, "영상"))
    try:
        videos = save_videos(uploads, os.path.join(job_dir, "영상"))
    except InputError as e:
        return failure(str(e), 400)
    if not takes_today():
        return failure("오늘 만들 수 있는 영상 수를 넘었습니다. 내일 다시 시도해 주세요.", 429)
    liked = [f for f in feelings if f != REVISIT]
    reviews = [review[:REVIEW_MAX], "좋았던 점: " + ", ".join(liked) if liked else "", REVISIT if REVISIT in feelings else ""]
    with open(os.path.join(job_dir, "job.json"), "w", encoding="utf-8") as fp:
        json.dump({"store": store, "reviews": [r for r in reviews if r], "videos": videos, "languages": ["ko"]}, fp, ensure_ascii=False)
    save_status(job_dir, state="running", step="앞선 작업을 기다리는 중")
    keep_awake()
    threading.Thread(target=write_and_render, args=(job_dir,), daemon=True).start()
    return jsonify({"success": True, "job_id": job_id, "notify": ""}), 202


def write_and_render(job_dir):
    """Claude가 지시서를 쓰고, 그대로 영상까지 만든다."""
    run(job_dir, app.logger)
    with open(os.path.join(job_dir, "status.json"), encoding="utf-8") as fp:
        status = json.load(fp)
    if status["state"] != "done" or not status["renderable"]:
        app.logger.error("손님 영상 지시서 실패 %s: %s", job_dir, status.get("error") or status.get("notes"))
        save_status(job_dir, "render", state="failed")
        return
    save_status(job_dir, "render", state="running", step="앞선 작업을 기다리는 중")
    render(job_dir, ["ko"], app.logger)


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

    store(stores.json의 매장)를 보내면 Claude가 자막을 쓰는 엔진으로 뒤에서 만든다. 함께 받는 것은 videos, feelings, review다.
    store가 없으면 예전 방식이다: videos (필수, 여러 개), store_name (필수), region, region_en, category, station_info,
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
    try:
        feelings = parse_feelings(form.get("feelings"))
    except InputError as e:
        return failure(str(e), 400)
    if form.get("store"):
        return create_with_engine(uploads, form["store"], feelings, field("review"))
    if not field("store_name"):
        return failure("가게 이름(store_name)이 없습니다.", 400)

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
    """{"state": "running" | "done" | "failed" | "gone"}. 만드는 중이면 step(1 장면, 2 자막, 3 영상), 끝났으면 captions와 video_url도 준다."""
    known = re.fullmatch(r"\w+", job_id)
    data = known and read_status(JOBS_DIR, job_id, "render")
    if not data and known:
        writing = read_status(JOBS_DIR, job_id, "status")     # 아직 영상 단계 전이면 지시서를 쓰는 중이다
        if writing and writing["state"] == "failed":
            return jsonify({"state": "failed"})
        if writing:
            return jsonify({"state": "running", "step": 2 if "Claude" in writing.get("step", "") else 1})
    if not data:
        return jsonify({"state": "gone"}), 404     # 없는 작업이거나, 서버가 다시 켜지면서 지워진 작업
    if data["state"] != "done":
        return jsonify({"state": data["state"], **({"step": 3} if data["state"] == "running" else {})})     # 자세한 이유는 서버 로그에 있다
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
