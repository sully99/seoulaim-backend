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


def width(text, size, track, path=TALK):
    f = ImageFont.truetype(path, round(size))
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


def caption(text, baseline=None, size=None, color=(255, 255, 255), st=STYLE):
    size = size or st["설명문구_크기"]
    y = (baseline or st["설명문구_위치"]) * H
    f = ImageFont.truetype(TALK, round(size))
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
    b = caption(name, st["설명문구_위치"] + st["가게이름_간격"] / H, st["가게이름_크기"], rgb, st)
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
        f = ImageFont.truetype(BOX, z)
        w = sum(f.getlength(c) for c in box) - 1.6 * (len(box) - 1)
        b = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(b).rectangle(((W - w) / 2 - 11, 330, (W + w) / 2 + 11, 413), fill=(24, 20, 16, 151))
        im = Image.alpha_composite(im, b)
        _row([(ImageDraw.Draw(im), (244, 244, 244, 255), {"anchor": "ls"})], box, f, -1.6, 330 + 41.5 + z * .355)
    return im
