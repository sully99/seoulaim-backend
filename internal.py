"""팀 내부용 편집 엔진 웹: 영상과 매장을 고르면 편집 지시서를 만들고, 그 지시서로 완성 영상을 만든다. 주소는 /internal"""
import hmac
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from datetime import datetime
from flask import Blueprint, Response, abort, current_app, jsonify, render_template, request, send_from_directory
import psycopg
import visits
from common import SITE_URL, WORK_LOCK, InputError, clean, save_status, save_videos

HERE = os.path.dirname(os.path.abspath(__file__))
JOBS = os.path.join(HERE, "internal_jobs")
MAKE = os.path.join(HERE, "skill_extracted", "matjip-bold-shortform", "scripts", "make.py")
LANGUAGES = {"ko": "한국어", "en": "영어", "ja": "일본어", "zh": "중국어"}
TYPED = "new"            # 매장 칸에서 "직접 입력"을 고른 값
START_LOCK = threading.Lock()
LOST_AFTER = 15 * 60    # 이만큼 소식이 없으면 서버가 꺼졌다 켜진 것으로 본다
AWAKE_EVERY = 5 * 60    # Render 무료 서버는 밖에서 오는 요청이 15분 동안 없으면 꺼지고 파일도 지워진다
AWAKE_FOR = 12 * 60 * 60     # 밤새 만들고 아침에 내려받을 수 있는 시간
AWAKE = {"until": 0}
GONE = "작업을 찾을 수 없습니다. 서버가 다시 시작돼 지워졌을 수 있으니 지시서부터 다시 만들어 주세요."

internal = Blueprint("internal", __name__, url_prefix="/internal")


def stores():
    with open(os.path.join(HERE, "stores.json"), encoding="utf-8") as f:
        return json.load(f)


def typed_store(form):
    """목록에 없는 매장의 정보를 화면에서 받는다. stores.json과 같은 모양으로 돌려준다."""
    field = lambda name: clean(form.get(name))
    lines = lambda name: [v for v in map(clean, form.get(name, "").splitlines()) if v]
    store = {"가게이름": field("name"), "지역": field("region"), "지역_영문": field("region_en"), "업종": field("category")}
    if not all(store.values()):
        raise InputError("가게 이름, 지역, 지역 영문, 업종을 모두 적어 주세요.")
    if not store["지역_영문"].isascii():
        raise InputError("지역 영문은 영어로 적어 주세요. 예: Seongsu")
    if field("place"):
        store["위치_장점"] = {"설명": field("place")}
    menus = lines("menus")
    return {**store, "사장님_포인트": [{"내용": p, "사실확인": False} for p in lines("points")], "메뉴": menus,
            "가장_밀고싶은_메뉴": menus[0] if menus else "", "피하고싶은_장면_표현": ""}


def form_token():
    """우리 화면에서 보낸 양식인지 확인하는 값"""
    return hmac.new(os.environ["INTERNAL_PASSWORD"].encode(), b"visits form", "sha256").hexdigest()


@internal.before_request
def team_only():
    """Claude 사용료가 나가는 화면이라 비밀번호가 없으면 아예 열지 않는다."""
    password = os.environ.get("INTERNAL_PASSWORD", "")
    if not password:
        return Response("서버에 INTERNAL_PASSWORD가 설정되지 않아 내부용 화면을 열 수 없습니다.", 503, mimetype="text/plain")
    auth = request.authorization
    if not auth or not hmac.compare_digest((auth.password or "").encode(), password.encode()):
        return Response("비밀번호가 필요합니다.", 401, {"WWW-Authenticate": 'Basic realm="seoulaim", charset="UTF-8"'}, mimetype="text/plain")
    # 다른 사이트가 로그인된 팀원의 브라우저로 몰래 요청하는 것을 막는다
    if request.method == "POST" and request.headers.get("X-Seoulaim") != "internal" and not (
            request.path == "/internal/visits" and hmac.compare_digest(request.form.get("token", ""), form_token())):
        return jsonify({"error": "이 화면에서 보낸 요청이 아닙니다."}), 403


def keep_awake():
    """작업을 시작하면 한동안 서버가 잠들지 않게 우리 주소를 가끔 부른다. 팀원이 노트북을 닫아도 작업이 이어지고 결과가 남는다."""
    url = os.environ.get("RENDER_EXTERNAL_URL")     # Render가 넣어 주는 값
    if not url:
        return
    with START_LOCK:
        running = AWAKE["until"] > 0
        AWAKE["until"] = time.time() + AWAKE_FOR
        if not running:
            threading.Thread(target=ping, args=(url + "/",), daemon=True).start()


def ping(url):
    while True:
        time.sleep(AWAKE_EVERY)
        with START_LOCK:     # 끝내기로 한 순간에 새 작업이 시간을 늘리면 아무도 부르지 않게 된다
            if AWAKE["until"] <= time.time():
                AWAKE["until"] = 0
                return
        try:
            urllib.request.urlopen(url, timeout=60).close()
        except OSError:
            pass     # 다음 차례에 다시 부른다


@internal.errorhandler(404)
def gone(_):
    return jsonify({"error": GONE}), 404


def run(job_dir, logger):
    """작업을 별도 프로그램으로 돌린다. 끝나면 쓰던 메모리가 모두 돌아와서 뒤이은 영상 제작에 영향이 없다."""
    while not WORK_LOCK.acquire(timeout=60):     # 앞선 영상이 길어져도 끊긴 것으로 보이지 않게 한다
        save_status(job_dir, state="running", step="앞선 작업을 기다리는 중")
    try:
        p = subprocess.run([sys.executable, os.path.join(HERE, "write_directive.py"), job_dir], stderr=subprocess.PIPE, text=True)
    finally:
        WORK_LOCK.release()
    if p.returncode:
        logger.error("내부용 지시서 작업 실패: %s\n%s", job_dir, p.stderr)
        save_status(job_dir, state="failed", error="지시서를 만들지 못했습니다. 서버 로그를 확인해 주세요.")


@internal.get("/")
def page():
    return render_template("internal.html", stores=stores())


@internal.post("/jobs")
def start():
    try:
        store = typed_store(request.form) if request.form.get("store") == TYPED else stores().get(request.form.get("store", ""))
    except InputError as e:
        return jsonify({"error": str(e)}), 400
    if not store:
        return jsonify({"error": "매장을 선택해 주세요."}), 400
    uploads = [f for f in request.files.getlist("videos") if f and f.filename]
    if not uploads:
        return jsonify({"error": "영상을 선택해 주세요."}), 400
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return jsonify({"error": "서버에 ANTHROPIC_API_KEY가 설정되지 않았습니다."}), 503
    reviews = [r for r in map(clean, request.form.get("reviews", "").splitlines()) if r]
    job_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    job_dir = os.path.join(JOBS, job_id)
    os.makedirs(os.path.join(job_dir, "영상"))
    try:
        videos = save_videos(uploads, os.path.join(job_dir, "영상"))
    except InputError as e:
        return jsonify({"error": str(e)}), 400
    with open(os.path.join(job_dir, "job.json"), "w", encoding="utf-8") as f:
        json.dump({"store_id": request.form["store"], "store": store, "reviews": reviews, "videos": videos}, f, ensure_ascii=False)
    save_status(job_dir, state="running", step="앞선 작업을 기다리는 중")
    keep_awake()
    threading.Thread(target=run, args=(job_dir, current_app.logger), daemon=True).start()
    return jsonify({"job_id": job_id}), 202


def job_file(job_id, name):
    """작업 폴더 안의 파일 경로. 없으면 404."""
    path = os.path.join(JOBS, job_id, name)
    if not re.fullmatch(r"\w+", job_id) or not os.path.exists(path):
        abort(404)
    return path


def read_status(folder, job_id, name):
    """작업의 진행 상태. 없으면 None. job_id는 부르는 쪽이 확인한다."""
    path = os.path.join(folder, job_id, name + ".json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if data["state"] == "running" and time.time() - data["time"] > LOST_AFTER:
        data = {"state": "failed", "error": "작업이 중간에 끊겼습니다. 다시 만들어 주세요."}
    return data


def progress(job_id, name):
    data = read_status(JOBS, job_id, name) if re.fullmatch(r"\w+", job_id) else None
    if not data:
        return jsonify({"state": "failed", "error": GONE}), 404
    # jsonify는 항목을 가나다순으로 바꿔서 지시서를 읽기 어렵게 만든다
    return Response(json.dumps(data, ensure_ascii=False), mimetype="application/json")


@internal.get("/jobs/<job_id>")
def status(job_id):
    return progress(job_id, "status")


@internal.get("/jobs/<job_id>/photos/<name>")
def photo(job_id, name):
    return send_from_directory(os.path.dirname(job_file(job_id, "사진")) + "/사진", name)


TRACEBACK = "Traceback (most recent call last):"


class RenderError(RuntimeError):
    """make.py가 멈췄을 때의 출력. why는 화면에 그대로 보여 줄 이유"""
    def __init__(self, code, log):
        super().__init__(f"종료 코드 {code}\n{log[-3000:]}")
        lines = [x.strip() for x in log.splitlines() if x.strip()]
        if code in (-9, 247) or "SIGKILL" in log:     # 247: make.py가 띄운 clip.py가 강제로 꺼졌을 때
            self.why = "서버가 작업을 강제로 껐습니다. 메모리가 모자랐을 가능성이 큽니다."
        elif "지시서를 고쳐야 합니다:" in lines:
            self.why = " ".join(lines[lines.index("지시서를 고쳐야 합니다:"):])
        else:
            if TRACEBACK in lines[1:]:     # ffmpeg가 남긴 이유는 파이썬 오류 바로 위에 있다
                lines = [" ".join(lines[:lines.index(TRACEBACK)][-3:])]
            self.why = lines[-1][-400:] if lines else f"종료 코드 {code}"


def render(job_dir, languages, logger):
    """언어마다 영상을 하나씩 만든다. 장면 보정은 첫 언어에서 한 번만 하고 나머지는 자막만 바꾼다."""
    directive = os.path.join(job_dir, "directive.json")
    with open(directive, encoding="utf-8") as f:
        scenes = len(json.load(f)["장면"]) + 1
    log_path = os.path.join(job_dir, "render.log")
    try:
        while not WORK_LOCK.acquire(timeout=60):     # 앞선 영상이 길어져도 끊긴 것으로 보이지 않게 한다
            save_status(job_dir, "render", state="running", step="앞선 작업을 기다리는 중")
        try:
            for lang in languages:
                with open(log_path, "w", encoding="utf-8") as log:
                    p = subprocess.Popen([sys.executable, MAKE, directive, "--lang", lang], stdout=log, stderr=subprocess.STDOUT,
                                         env={**os.environ, "PYTHONUNBUFFERED": "1"})
                while p.poll() is None:
                    with open(log_path, encoding="utf-8", errors="replace") as f:
                        made = len(re.findall(r"^  \d+\. ", f.read(), re.M))
                    step = f"장면 {made + 1}/{scenes} 다듬는 중" if lang == languages[0] and made < scenes else f"{LANGUAGES[lang]} 자막을 입히는 중"
                    save_status(job_dir, "render", state="running", step=step)
                    time.sleep(2)
                if p.returncode:
                    with open(log_path, encoding="utf-8", errors="replace") as f:
                        raise RenderError(p.returncode, f.read())
        finally:
            WORK_LOCK.release()
        save_status(job_dir, "render", state="done", languages=languages)
    except Exception as e:
        logger.exception("내부용 영상 제작 실패: %s", job_dir)
        why = getattr(e, "why", "서버 로그를 확인해 주세요.")
        save_status(job_dir, "render", state="failed", error=f"영상을 만들지 못했습니다. 이유: {why}")


@internal.post("/jobs/<job_id>/videos")
def start_videos(job_id):
    """{"languages": ["ko", "en"], "number": "123456"}. number가 비면 새로 만든다."""
    path = job_file(job_id, "directive.json")
    job_dir = os.path.dirname(path)
    body = request.get_json(silent=True) or {}
    languages = [k for k in LANGUAGES if k in (body.get("languages") or [])]
    if not languages:
        return jsonify({"error": "언어를 하나 이상 골라 주세요."}), 400
    number = str(body.get("number") or "").strip().upper() or f"{random.SystemRandom().randrange(1, 10**6):06d}"
    if not re.fullmatch(r"[0-9A-Z]{6}", number):
        return jsonify({"error": "고유번호는 숫자와 영문 6자리입니다."}), 400
    with open(os.path.join(job_dir, "job.json"), encoding="utf-8") as f:
        store_id = json.load(f)["store_id"]
    try:
        if store_id == TYPED:
            raise visits.NoDatabase     # 목록에 없는 매장은 방문 인증을 받을 수 없다
        if not visits.add_number(number, store_id):
            return jsonify({"error": "이미 다른 매장에서 쓰는 고유번호입니다."}), 409
        registered = True
    except (visits.NoDatabase, psycopg.Error):
        registered = False      # 등록하지 못해도 영상은 만들 수 있다. 번호는 나중에 방문 인증 화면에서 등록한다.
    with START_LOCK:
        now = os.path.join(job_dir, "render.json")
        if os.path.exists(now):
            with open(now, encoding="utf-8") as f:
                data = json.load(f)
            if data["state"] == "running" and time.time() - data["time"] <= LOST_AFTER:
                return jsonify({"error": "이미 만들고 있습니다."}), 409
        with open(path, encoding="utf-8") as f:
            directive = json.load(f)
        directive["고유번호"]["번호"] = number
        with open(path, "w", encoding="utf-8") as f:
            json.dump(directive, f, ensure_ascii=False, indent=2)
        save_status(job_dir, "render", state="running", step="앞선 작업을 기다리는 중")
    keep_awake()
    threading.Thread(target=render, args=(job_dir, languages, current_app.logger), daemon=True).start()
    return jsonify({"number": number, "registered": registered}), 202


@internal.get("/jobs/<job_id>/videos")
def video_status(job_id):
    return progress(job_id, "render")


@internal.get("/jobs/<job_id>/videos/<lang>")
def video(job_id, lang):
    if lang not in LANGUAGES:
        abort(404)
    with open(job_file(job_id, "directive.json"), encoding="utf-8") as f:
        name, ext = os.path.splitext(json.load(f)["출력"])
    name += ext if lang == "ko" else f"_{lang}{ext}"
    return send_from_directory(os.path.dirname(job_file(job_id, name)), name, as_attachment="download" in request.args)


@internal.route("/visits", methods=["GET", "POST"])
def visit_page():
    """운영자 페이지(M2)가 생기기 전까지 PIN과 고유번호를 넣고 기록을 보는 화면"""
    message, data = "", None
    try:
        if request.method == "POST" and request.form.get("form") == "benefit":
            store_id = request.form.get("store", "")
            benefit = {k: request.form.get(k, "").strip() for k in visits.LANGUAGES}
            if store_id not in stores() or any(len(v) > 100 for v in benefit.values()):
                message = "혜택은 언어마다 100자까지 적을 수 있습니다."
            elif any(benefit.values()) and not benefit["ko"]:
                message = "한국어 혜택을 먼저 적어 주세요."
            else:
                visits.set_benefit(store_id, benefit)
                message = "방문 혜택을 저장했습니다." if benefit["ko"] else "방문 혜택을 지웠습니다."
        elif request.method == "POST":
            store_id, pin, number = (request.form.get(k, "").strip() for k in ("store", "pin", "number"))
            number = number.upper()
            if store_id not in stores() or (pin and not re.fullmatch(r"[0-9]{4}", pin)) or (number and not re.fullmatch(r"[0-9A-Z]{6}", number)):
                message = "PIN은 숫자 4자리, 고유번호는 숫자와 영문 6자리입니다."
            else:
                done = []
                if pin:
                    visits.set_pin(store_id, pin)
                    done.append("PIN을 저장했습니다.")
                if number:
                    done.append(f"고유번호 {number}를 등록했습니다." if visits.add_number(number, store_id)
                                else f"{number}는 이미 다른 매장에서 쓰는 번호입니다.")
                message = " ".join(done) or "PIN이나 고유번호를 적어 주세요."
        data = visits.overview()
    except visits.NoDatabase:
        message = "아직 데이터베이스가 연결되지 않았습니다. 서버에 DATABASE_URL을 넣어 주세요."
    except psycopg.Error as e:
        current_app.logger.error("방문 인증 DB 오류: %s", e)
        message = "데이터베이스에 연결하지 못했습니다. DATABASE_URL을 확인해 주세요."
    return render_template("visits.html", stores=stores(), data=data, message=message, token=form_token(), site=SITE_URL)
