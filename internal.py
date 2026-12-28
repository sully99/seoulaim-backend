"""팀 내부용 편집 엔진 웹: 영상과 매장을 고르면 편집 지시서를 만들어 보여 준다. 주소는 /internal"""
import hmac
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from flask import Blueprint, Response, abort, current_app, jsonify, render_template, request, send_from_directory
from common import WORK_LOCK, InputError, clean, save_status, save_videos

HERE = os.path.dirname(os.path.abspath(__file__))
JOBS = os.path.join(HERE, "internal_jobs")
LOST_AFTER = 15 * 60    # 이만큼 소식이 없으면 서버가 꺼졌다 켜진 것으로 본다

internal = Blueprint("internal", __name__, url_prefix="/internal")


def stores():
    with open(os.path.join(HERE, "stores.json"), encoding="utf-8") as f:
        return json.load(f)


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
    if request.method == "POST" and request.headers.get("X-Seoulaim") != "internal":
        return jsonify({"error": "이 화면에서 보낸 요청이 아닙니다."}), 403


def run(job_dir, logger):
    """작업을 별도 프로그램으로 돌린다. 끝나면 쓰던 메모리가 모두 돌아와서 뒤이은 영상 제작에 영향이 없다."""
    with WORK_LOCK:
        p = subprocess.run([sys.executable, os.path.join(HERE, "write_directive.py"), job_dir], stderr=subprocess.PIPE, text=True)
    if p.returncode:
        logger.error("내부용 지시서 작업 실패: %s\n%s", job_dir, p.stderr)
        save_status(job_dir, state="failed", error="지시서를 만들지 못했습니다. 서버 로그를 확인해 주세요.")


@internal.get("/")
def page():
    return render_template("internal.html", stores=stores())


@internal.post("/jobs")
def start():
    store = stores().get(request.form.get("store", ""))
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
        json.dump({"store": store, "reviews": reviews, "videos": videos}, f, ensure_ascii=False)
    save_status(job_dir, state="running", step="앞선 작업을 기다리는 중")
    threading.Thread(target=run, args=(job_dir, current_app.logger), daemon=True).start()
    return jsonify({"job_id": job_id}), 202


@internal.get("/jobs/<job_id>")
def status(job_id):
    path = os.path.join(JOBS, os.path.basename(job_id), "status.json")
    if not os.path.exists(path):
        return jsonify({"state": "failed", "error": "작업을 찾을 수 없습니다. 서버가 다시 시작됐을 수 있으니 다시 만들어 주세요."}), 404
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if data["state"] == "running" and time.time() - data["time"] > LOST_AFTER:
        data = {"state": "failed", "error": "작업이 중간에 끊겼습니다. 다시 만들어 주세요."}
    # jsonify는 항목을 가나다순으로 바꿔서 지시서를 읽기 어렵게 만든다
    return Response(json.dumps(data, ensure_ascii=False), mimetype="application/json")


@internal.get("/jobs/<job_id>/photos/<name>")
def photo(job_id, name):
    if job_id != os.path.basename(job_id):
        abort(404)
    return send_from_directory(os.path.join(JOBS, job_id, "사진"), name)
