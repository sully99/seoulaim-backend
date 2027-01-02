"""영상이 완성되면 손님에게 결과 링크를 이메일로 보낸다. 보내는 일은 Resend가 한다.

Render 무료 서버는 일반 메일 통로(SMTP)를 막아서, 웹 주소로 보내는 서비스를 쓴다.
"""
import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from common import SITE_URL

RESEND = "https://api.resend.com/emails"

# 제목, 본문, 버튼, 안내. 무료 서버는 다시 켜지면 영상을 지우므로 바로 저장하라고 알린다.
TEXTS = {
    "ko": ("{store} 영상이 완성됐어요", "직접 찍은 영상으로 만든 숏폼이 완성됐어요. 아래 버튼을 눌러 확인하고 저장하세요.", "영상 보기",
           "영상은 오래 보관되지 않아요. 오늘 안에 저장해 주세요."),
    "en": ("Your {store} video is ready", "The short made from your clips is ready. Tap the button to watch and save it.", "Watch video",
           "We don't keep videos for long, so please save yours today."),
    "ja": ("{store}の動画が完成しました", "撮影した動画から作ったショート動画が完成しました。下のボタンから確認して保存してください。", "動画を見る",
           "動画は長く保管されません。今日中に保存してください。"),
    "zh": ("你的{store}视频已完成", "用你拍摄的素材制作的短视频已完成。请点击下方按钮查看并保存。", "查看视频",
           "视频不会长期保存，请在今天内保存。"),
}


def can_send(address):
    """보낼 준비가 됐고 주소 모양이 맞는지"""
    return bool(os.environ.get("RESEND_API_KEY") and len(address) <= 254 and re.fullmatch(r"[^\s@,;<>\"]+@[^\s@,;<>\"]+\.[^\s@,;<>\"]+", address))


def send_done(address, job_id, store_name, language):
    """완성 메일을 보낸다. 끝내 못 보내면 예외. 예외 글에 주소를 넣지 않는다."""
    subject, body, button, note = TEXTS.get(language, TEXTS["ko"])
    subject = subject.format(store=store_name[:50])
    url = f"{SITE_URL}/result?job={job_id}"
    page = f"""<div style="max-width:440px;margin:0 auto;padding:32px 20px;font-family:-apple-system,sans-serif;color:#0e2c36">
<p style="font-size:20px;font-weight:700;margin:0 0 12px">{html.escape(subject)}</p>
<p style="font-size:15px;line-height:1.6;margin:0 0 24px">{body}</p>
<a href="{url}" style="display:block;padding:15px;border-radius:13px;background:#0e2c36;color:#fff;font-size:16px;font-weight:700;text-align:center;text-decoration:none">{button}</a>
<p style="font-size:13px;line-height:1.5;color:#52666b;margin:20px 0 0">{note}</p>
<p style="font-size:13px;color:#52666b;margin:24px 0 0">SEOULAIM</p></div>"""
    req = urllib.request.Request(RESEND, json.dumps({
        "from": os.environ.get("MAIL_FROM", "SEOULAIM <video@seoulaim.com>"), "to": [address], "subject": subject,
        "html": page, "text": f"{body}\n\n{url}\n\n{note}\n\nSEOULAIM"}).encode(), {
        "Authorization": "Bearer " + os.environ["RESEND_API_KEY"].strip(), "Content-Type": "application/json",
        "User-Agent": "seoulaim-backend/1.0",
        "Idempotency-Key": "done-" + job_id})      # 다시 보내도 메일은 한 통만 간다
    for wait in (5, 20, None):
        try:
            urllib.request.urlopen(req, timeout=15).close()
            return
        except urllib.error.HTTPError as e:
            why = f"응답 {e.code}: " + e.read().decode("utf-8", "replace").replace(address, "(주소)")[:300]
            again = e.code == 429 or e.code >= 500
        except OSError as e:
            why, again = f"연결 실패: {e}", True
        if not again or wait is None:
            raise RuntimeError(why)
        time.sleep(wait)
