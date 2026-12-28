"""자막·상단 고정 문구·클로징 그리기. 스타일 값은 여기서만 관리한다(1080x1920 기준)."""
import os
import sys
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1920
F = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fonts")
TITLE, BOX, TALK = (os.path.join(F, n) for n in ("Gloock-Regular.ttf", "Paperlogy-5Medium.ttf", "NotoSansKR-Bold.otf"))
STYLE = {
    "설명문구_크기": 68, "설명문구_위치": 0.5885, "설명문구_자간": -0.045,
    "가게이름_크기": 44, "가게이름_색": "FFDC60", "가게이름_간격": 66,
    "제목_크기": 132, "박스_크기": 58,
}
SHADOWS = ((16, 2, 1.45), (5, 3, 0.94))   # (흐림, 아래로 밀기, 농도)
MAX_W = 0.90
KOREAN = TALK
LANGUAGES = {"ko": None, "en": (TALK, -0.01), "ja": (os.path.join(F, "NotoSansJP-Bold.otf"), 0), "zh": (os.path.join(F, "NotoSansSC-Bold.otf"), 0)}
NUMBER = {"왼쪽 아래": 60, "오른쪽 아래": 160}   # 화면 가장자리에서 띄우는 거리. 오른쪽은 SNS 앱의 버튼 자리라 더 띄운다
NUMBER_Y = 1420                                # 이보다 아래는 SNS 앱의 설명 글에 가려진다


def use(lang, st):
    """자막 글꼴과 자간을 언어에 맞춘다. 한국어는 원래 스타일 그대로다."""
    global TALK, BOX
    if LANGUAGES[lang]:
        TALK, st["설명문구_자간"] = LANGUAGES[lang]
        BOX = TALK if lang in ("ja", "zh") else BOX


def width(text, size, track, path=None):
    f = ImageFont.truetype(path or TALK, round(size))
    return sum(f.getlength(c) for c in text) + track * size * (len(text) - 1)


def _row(draws, text, f, track, y):
    adv = [f.getlength(c) for c in text]
    x = (W - sum(adv) - track * (len(text) - 1)) / 2
    for c, a in zip(text, adv):
        for d, fill, kw in draws:
            d.text((x, y), c, font=f, fill=fill, **kw)
        x += a + track


def _black(m):
    z = Image.new("L", m.size, 0)
    return Image.merge("RGBA", (z, z, z, m))


def caption(text, baseline=None, size=None, color=(255, 255, 255), st=STYLE, font=None):
    font = font or TALK
    size = size or st["설명문구_크기"]
    size *= min(1, MAX_W * W / max(1, width(text, size, st["설명문구_자간"], font)))   # 긴 외국어 자막은 화면에 맞게 줄인다
    y = (baseline or st["설명문구_위치"]) * H
    f = ImageFont.truetype(font, round(size))
    m, t = Image.new("L", (W, H), 0), Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _row([(ImageDraw.Draw(m), 255, {"anchor": "ls"}), (ImageDraw.Draw(t), color + (255,), {"anchor": "ls"})],
         text, f, st["설명문구_자간"] * size, y)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for blur, dy, op in SHADOWS:
        s = m.transform((W, H), Image.AFFINE, (1, 0, 0, 0, 1, -dy)).filter(ImageFilter.GaussianBlur(blur))
        out = Image.alpha_composite(out, _black(s.point(lambda v: min(255, round(v * op)))))
    return Image.alpha_composite(out, t)


def closing(line, name, st=STYLE):
    c = st["가게이름_색"].lstrip("#")
    rgb = tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    b = caption(name, st["설명문구_위치"] + st["가게이름_간격"] / H, st["가게이름_크기"], rgb, st, KOREAN)   # 간판과 같은 한글 이름
    return Image.alpha_composite(b, caption(line, st=st))


def header(title, box, st=STYLE):
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if title:
        f = ImageFont.truetype(TITLE, st["제목_크기"])
        m, t = Image.new("L", (W, H), 0), Image.new("RGBA", (W, H), (0, 0, 0, 0))
        _row([(ImageDraw.Draw(m), 255, {"stroke_width": 2, "stroke_fill": 255}),
              (ImageDraw.Draw(t), (255, 255, 255, 255), {})], title, f, -3, 164)
        im = Image.alpha_composite(_black(m.filter(ImageFilter.GaussianBlur(3)).point(lambda v: round(v * .45))), t)
    if box:
        z = st["박스_크기"]
        z = round(z * min(1, MAX_W * W / width(box, z, 0, BOX)))
        f = ImageFont.truetype(BOX, z)
        w = sum(f.getlength(c) for c in box) - 1.6 * (len(box) - 1)
        b = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(b).rectangle(((W - w) / 2 - 11, 330, (W + w) / 2 + 11, 413), fill=(24, 20, 16, 151))
        im = Image.alpha_composite(im, b)
        _row([(ImageDraw.Draw(im), (244, 244, 244, 255), {"anchor": "ls"})], box, f, -1.6, 330 + 41.5 + z * .355)
    return im


def number(code, place):
    """영상에 넣는 고유번호. 관광객이 매장에서 이 번호를 입력한다."""
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(KOREAN, 40)
    line = f"SEOULAIM {code}"
    w = f.getlength(line)
    x = NUMBER[place] if place.startswith("왼쪽") else W - NUMBER[place] - w
    d.rounded_rectangle((x - 18, NUMBER_Y - 32, x + w + 18, NUMBER_Y + 32), 10, fill=(24, 20, 16, 170))
    d.text((x, NUMBER_Y), line, font=f, fill=(255, 255, 255, 255), anchor="lm")
    return im
