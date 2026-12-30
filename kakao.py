"""카카오 로그인과 "나에게 보내기". 영상이 완성되면 로그인한 손님의 나와의 채팅에 결과 링크를 보낸다.

나와의 채팅은 메모용이라 도착해도 휴대폰 알림이 울리지 않는다(카카오 정책).
토큰은 손님이 볼 수 있는 작업 폴더(jobs/)에 절대 쓰지 않고 Postgres에만 둔다.
"""
import hashlib
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
import psycopg
from flask import Blueprint, current_app, jsonify, redirect, request
from common import SITE_URL
from visits import NoDatabase, connect

AUTH = "https://kauth.kakao.com"
API = "https://kapi.kakao.com"
SCOPE = "talk_message"
REDIRECT_URI = SITE_URL + "/login/kakao"
SESSION_DAYS = 60       # 카카오 리프레시 토큰의 유효기간과 같다

DONE = {
    "ko": ("영상이 완성됐어요! 아래 버튼을 눌러 확인하고 저장하세요.", "영상 보기"),
    "en": ("Your video is ready! Tap the button below to watch and save it.", "Watch video"),
    "ja": ("動画が完成しました！下のボタンから確認して保存してください。", "動画を見る"),
    "zh": ("视频已完成！点击下方按钮查看并保存。", "查看视频"),
}

kakao = Blueprint("kakao", __name__, url_prefix="/kakao")


class KakaoError(RuntimeError):
    """카카오가 거절한 요청. 메시지에 토큰을 넣지 않는다."""
    def __init__(self, status, body):
        super().__init__(f"카카오 응답 {status}: {body[:300]}")
        self.status = status


def call(url, form=None, token=None):
    """form이 있으면 POST, 없으면 GET"""
    req = urllib.request.Request(url, urllib.parse.urlencode(form).encode() if form else None)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        raise KakaoError(e.code, e.read().decode("utf-8", "replace")) from None


def app_keys():
    keys = {"client_id": os.environ.get("KAKAO_REST_API_KEY", "").strip(), "client_secret": os.environ.get("KAKAO_CLIENT_SECRET", "").strip()}
    return {k: v for k, v in keys.items() if v}


def hashed(session):
    return hashlib.sha256(session.encode()).hexdigest()


# ---------- 로그인 ----------
@kakao.get("/start")
def start():
    """카카오 동의 화면으로 보낸다. state는 화면이 만들어 돌아왔을 때 비교한다."""
    keys = app_keys()
    if "client_id" not in keys:
        return redirect(SITE_URL + "/login?kakao=off")
    return redirect(AUTH + "/oauth/authorize?" + urllib.parse.urlencode({
        "client_id": keys["client_id"], "redirect_uri": REDIRECT_URI, "response_type": "code",
        "scope": SCOPE, "state": request.args.get("state", "")[:100]}))


@kakao.post("/login")
def login():
    """{"code"} -> {"session", "notify"}. notify가 false면 메시지 전송에 동의하지 않은 손님이다."""
    body = request.get_json(silent=True)
    code = body.get("code") if isinstance(body, dict) else None
    if not isinstance(code, str) or not code:
        return jsonify({"error": "bad_request"}), 400
    try:
        t = call(AUTH + "/oauth/token", {"grant_type": "authorization_code", "redirect_uri": REDIRECT_URI, "code": code, **app_keys()})
        kakao_id = call(API + "/v1/user/access_token_info", token=t["access_token"])["id"]
        session = secrets.token_urlsafe(32)
        with connect() as db:
            db.execute("""insert into kakao_tokens values (%s, %s, %s, now() + make_interval(secs => %s))
                on conflict (kakao_id) do update set access_token = excluded.access_token,
                refresh_token = excluded.refresh_token, expires_at = excluded.expires_at""",
                       (kakao_id, t["access_token"], t["refresh_token"], t["expires_in"]))
            db.execute("delete from kakao_sessions where created_at < now() - make_interval(days => %s)", (SESSION_DAYS,))
            db.execute("insert into kakao_sessions (session_hash, kakao_id) values (%s, %s)", (hashed(session), kakao_id))
    except (KakaoError, OSError, KeyError, ValueError, NoDatabase, psycopg.Error) as e:
        current_app.logger.error("카카오 로그인 실패: %s %s", type(e).__name__, e)
        return jsonify({"error": "kakao_failed"}), 502
    return jsonify({"session": session, "notify": SCOPE in t.get("scope", "").split()})


# ---------- 완성 알림 ----------
def access_token(db, kakao_id, renew=False):
    """쓸 수 있는 액세스 토큰. 곧 끝나거나 renew면 리프레시 토큰으로 새로 받는다."""
    row = db.execute("select access_token, refresh_token, expires_at > now() + interval '5 minutes' as fresh "
                     "from kakao_tokens where kakao_id = %s for update", (kakao_id,)).fetchone()
    if row["fresh"] and not renew:
        return row["access_token"]
    t = call(AUTH + "/oauth/token", {"grant_type": "refresh_token", "refresh_token": row["refresh_token"], **app_keys()})
    # 리프레시 토큰은 끝날 때가 가까울 때만 새로 온다
    db.execute("update kakao_tokens set access_token = %s, refresh_token = %s, expires_at = now() + make_interval(secs => %s) where kakao_id = %s",
               (t["access_token"], t.get("refresh_token") or row["refresh_token"], t["expires_in"], kakao_id))
    db.commit()
    return t["access_token"]


def logged_in(session):
    """완성 알림을 보낼 수 있는 카카오 로그인인지. DB에 닿지 못하면 False로 보고 영상은 계속 만든다."""
    if not session or not app_keys().get("client_id"):
        return False
    try:
        with connect() as db:
            return db.execute("select 1 from kakao_sessions where session_hash = %s and created_at > now() - make_interval(days => %s)",
                              (hashed(session), SESSION_DAYS)).fetchone() is not None
    except (NoDatabase, psycopg.Error) as e:
        current_app.logger.error("카카오 로그인 확인 실패: %s", type(e).__name__)
        return False


def send_done(session, job_id, store_name, language):
    """나와의 채팅에 완성 메시지와 결과 링크를 보낸다. 로그인이 없거나 만료됐으면 False, 실패하면 예외."""
    text, button = DONE.get(language, DONE["ko"])
    url = f"{SITE_URL}/result?job={job_id}"
    template = json.dumps({"object_type": "text", "text": f"[{store_name[:50]}] {text}",
                           "link": {"web_url": url, "mobile_web_url": url}, "button_title": button}, ensure_ascii=False)
    with connect() as db:
        user = db.execute("select kakao_id from kakao_sessions where session_hash = %s and created_at > now() - make_interval(days => %s)",
                          (hashed(session), SESSION_DAYS)).fetchone()
        if not user:
            return False
        send = lambda token: call(API + "/v2/api/talk/memo/default/send", {"template_object": template}, token)
        try:
            send(access_token(db, user["kakao_id"]))
        except KakaoError as e:
            if e.status != 401:
                raise
            send(access_token(db, user["kakao_id"], renew=True))
    return True
