"""방문 인증(M1) 서버: 고유번호와 유입 SNS를 받고, 직원 PIN까지 통과하면 방문을 확정한다.

기록은 Postgres(DATABASE_URL)에 남긴다. Render의 디스크는 서버가 다시 시작될 때마다 지워진다.
실패하면 4xx/5xx와 {"error": 화면이 문구를 고를 이름}을 돌려준다. 문구는 화면이 손님 언어로 보여 준다.
"""
import json
import os
import re
import threading
import uuid
import psycopg
from flask import Blueprint, current_app, jsonify, request
from psycopg.rows import dict_row
from werkzeug.security import check_password_hash, generate_password_hash

HERE = os.path.dirname(os.path.abspath(__file__))
LANGUAGES = ("ko", "en", "ja", "zh")
SNS = ("instagram", "youtube", "tiktok", "xiaohongshu", "other")
DAILY_LIMIT = 3             # 같은 기기가 하루(한국 시간)에 인증할 수 있는 횟수
# PIN을 이만큼 틀리면 LOCK_MINUTES분 동안 잠근다. 기기 값은 손님이 지울 수 있어서 매장 전체 한도도 둔다.
DEVICE_TRIES, STORE_TRIES, LOCK_MINUTES = 5, 30, 10

SCHEMA = """
create table if not exists store_pins (store_id text primary key, pin_hash text not null);
create table if not exists store_benefits (store_id text primary key, ko text not null, en text not null, ja text not null, zh text not null);
create table if not exists video_numbers (number text primary key, store_id text not null, created_at timestamptz not null default now());
create table if not exists visits (
    id uuid primary key, store_id text not null, number text not null references video_numbers(number),
    sns text not null, language text not null, device text not null,
    created_at timestamptz not null default now(), confirmed_at timestamptz);
create index if not exists visits_device on visits (device, created_at);
create table if not exists pin_failures (store_id text not null, device text not null, at timestamptz not null default now());
create index if not exists pin_failures_store on pin_failures (store_id, at);
create table if not exists kakao_tokens (kakao_id bigint primary key, access_token text not null, refresh_token text not null, expires_at timestamptz not null);
create table if not exists kakao_sessions (session_hash text primary key, kakao_id bigint not null references kakao_tokens(kakao_id), created_at timestamptz not null default now());
"""
TODAY = "(now() at time zone 'Asia/Seoul')::date"

visits = Blueprint("visits", __name__, url_prefix="/visits")
ready = threading.Event()


class NoDatabase(Exception):
    pass


def stores():
    with open(os.path.join(HERE, "stores.json"), encoding="utf-8") as f:
        return json.load(f)


def connect():
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise NoDatabase
    db = psycopg.connect(url, connect_timeout=10, row_factory=dict_row)
    if not ready.is_set():
        # 두 요청이 동시에 표를 만들다 부딪히지 않게 한다
        db.execute("select pg_advisory_xact_lock(1)")
        db.execute(SCHEMA)
        db.commit()
        ready.set()
    return db


def fail(name, status):
    return jsonify({"error": name}), status


@visits.errorhandler(NoDatabase)
def no_database(_):
    return fail("no_database", 503)


@visits.errorhandler(psycopg.Error)
def database_error(e):
    current_app.logger.error("방문 인증 DB 오류: %s", e)
    return fail("server_error", 503)


def text(body, name, limit):
    value = body.get(name)
    return value.strip() if isinstance(value, str) and len(value) <= limit else ""


def confirmed_today(db, device):
    """이 기기가 오늘 인증한 횟수. 같은 기기의 요청은 한 번에 하나씩 처리한다."""
    db.execute("select pg_advisory_xact_lock(2, hashtext(%s))", (device,))
    return db.execute(f"select count(*) n from visits where device = %s and (confirmed_at at time zone 'Asia/Seoul')::date = {TODAY}",
                      (device,)).fetchone()["n"]


@visits.get("/stores/<store_id>")
def store(store_id):
    """QR로 들어온 매장 페이지가 보여 줄 정보"""
    s = stores().get(store_id)
    if not s:
        return fail("unknown_store", 404)
    try:
        with connect() as db:
            benefit = db.execute("select ko, en, ja, zh from store_benefits where store_id = %s", (store_id,)).fetchone()
    except (NoDatabase, psycopg.Error) as e:
        current_app.logger.error("방문 혜택을 읽지 못했습니다: %s", e)
        benefit = None      # 혜택을 못 읽어도 매장 페이지는 열려야 한다
    return jsonify({"id": store_id, "name": s["가게이름"], "region": s["지역"], "region_en": s["지역_영문"], "benefit": benefit})


@visits.post("")
def start():
    """{"store", "number", "sns", "language", "device"} -> 201 {"visit_id"}. 아직 미확정이다."""
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    store_id, number, sns = text(body, "store", 50), text(body, "number", 20).upper(), text(body, "sns", 20)
    language, device = text(body, "language", 20), text(body, "device", 100)
    if store_id not in stores():
        return fail("unknown_store", 404)
    if sns not in SNS or not language or len(device) < 16:
        return fail("bad_request", 400)
    with connect() as db:
        if confirmed_today(db, device) >= DAILY_LIMIT:
            return fail("daily_limit", 429)
        if not db.execute("select 1 from video_numbers where number = %s and store_id = %s", (number, store_id)).fetchone():
            return fail("wrong_number", 404)
        # 뒤로 갔다가 다시 누른 경우 미확정 기록을 새로 쌓지 않는다
        old = db.execute(f"""update visits set sns = %s, language = %s where id = (
            select id from visits where device = %s and store_id = %s and number = %s and confirmed_at is null
            and (created_at at time zone 'Asia/Seoul')::date = {TODAY} order by created_at desc limit 1) returning id""",
                         (sns, language, device, store_id, number)).fetchone()
        visit_id = old["id"] if old else uuid.uuid4()
        if not old:
            db.execute("insert into visits (id, store_id, number, sns, language, device) values (%s, %s, %s, %s, %s, %s)",
                       (visit_id, store_id, number, sns, language, device))
    return jsonify({"visit_id": str(visit_id)}), 201


@visits.post("/<uuid:visit_id>/confirm")
def confirm(visit_id):
    """{"device", "pin"} -> 200 {"confirmed": true}. 직원이 PIN을 누르면 방문이 확정된다."""
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    device, pin = text(body, "device", 100), text(body, "pin", 4)
    with connect() as db:
        used = confirmed_today(db, device)
        v = db.execute("select store_id, confirmed_at from visits where id = %s and device = %s and created_at > now() - interval '1 day'",
                       (visit_id, device)).fetchone()
        if not v:
            return fail("unknown_visit", 404)
        if v["confirmed_at"]:
            return jsonify({"confirmed": True})
        if used >= DAILY_LIMIT:
            return fail("daily_limit", 429)
        wrong = db.execute("""select count(*) total, count(*) filter (where device = %s) mine from pin_failures
            where store_id = %s and at > now() - make_interval(mins => %s)""", (device, v["store_id"], LOCK_MINUTES)).fetchone()
        if wrong["mine"] >= DEVICE_TRIES or wrong["total"] >= STORE_TRIES:
            return fail("locked", 429)
        saved = db.execute("select pin_hash from store_pins where store_id = %s", (v["store_id"],)).fetchone()
        if not saved:
            return fail("pin_not_set", 503)
        if not check_password_hash(saved["pin_hash"], pin):
            db.execute("insert into pin_failures (store_id, device) values (%s, %s)", (v["store_id"], device))
            return fail("wrong_pin", 403)
        db.execute("update visits set confirmed_at = now() where id = %s", (visit_id,))
    return jsonify({"confirmed": True})


# ---------- 내부용 화면이 쓰는 것 (비밀번호는 internal.py가 확인한다) ----------
def set_pin(store_id, pin):
    with connect() as db:
        db.execute("insert into store_pins values (%s, %s) on conflict (store_id) do update set pin_hash = excluded.pin_hash",
                   (store_id, generate_password_hash(pin, "pbkdf2:sha256:100000")))


def set_benefit(store_id, benefit):
    """{"ko", "en", "ja", "zh"} 방문 혜택 문구를 저장한다. 모두 비면 혜택을 지운다."""
    with connect() as db:
        db.execute("delete from store_benefits where store_id = %s", (store_id,))
        if any(benefit.values()):
            db.execute("insert into store_benefits (store_id, ko, en, ja, zh) values (%s, %s, %s, %s, %s)",
                       (store_id, *(benefit[k] for k in LANGUAGES)))


def add_number(number, store_id):
    """고유번호를 매장에 등록한다. 이미 다른 매장의 번호면 False."""
    with connect() as db:
        db.execute("insert into video_numbers (number, store_id) values (%s, %s) on conflict do nothing", (number, store_id))
        return db.execute("select store_id from video_numbers where number = %s", (number,)).fetchone()["store_id"] == store_id


def overview():
    with connect() as db:
        return {
            "benefits": {r["store_id"]: r for r in db.execute("select * from store_benefits")},
            "pins": [r["store_id"] for r in db.execute("select store_id from store_pins")],
            "numbers": db.execute("""select n.number, n.store_id, count(v.confirmed_at) visits from video_numbers n
                left join visits v using (number) group by n.number, n.store_id, n.created_at order by n.created_at desc limit 100""").fetchall(),
            "recent": db.execute("""select to_char(created_at at time zone 'Asia/Seoul', 'MM-DD HH24:MI') as at, store_id, number, sns, language,
                confirmed_at is not null as confirmed from visits order by created_at desc limit 50""").fetchall(),
        }
