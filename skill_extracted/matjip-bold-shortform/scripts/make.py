#!/usr/bin/env python3
"""편집 지시서(JSON) 하나로 맛집 숏폼을 만든다.
  python3 make.py 지시서.json --check     빠진 곳과 위험한 문구만 점검
  python3 make.py 지시서.json --preview   보정 없이 자막 위치만 빠르게 확인 (확인_자막.png)
  python3 make.py 지시서.json             영상 출력 + 확인_완성.png
  python3 make.py 지시서.json --only 3,5  해당 장면만 다시 보정하고 나머지는 재사용
  python3 make.py 지시서.json --lang en   자막_언어별에 있는 언어(ko, en, ja, zh)로 만든다. 장면은 재사용한다"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
import text
from media import FPS, OH, ONE, OW, duration, fit, grade, run, shrink

HERE = os.path.dirname(os.path.abspath(__file__))
MODES = ("고정", "이동", "배속", "사진")


def make_clip(s, path, out, sec):
    """원본 줄이기 -> 보정 -> 색감 순서로 하나씩 돌린다. 확대 값을 돌려준다."""
    t0, n = s["시작"], max(2, round((s["끝"] - s["시작"]) * FPS))
    if s["방식"] == "배속":
        t0, n = 0, round(s["끝"] * FPS) + 10
    src, fixed = out + ".src", out + ".mjpeg"
    shutil.rmtree(src, ignore_errors=True)
    shrink(path, t0, n, src)
    p = subprocess.run([sys.executable, os.path.join(HERE, "clip.py"), json.dumps(s), src, fixed, str(sec)], stdout=subprocess.PIPE, text=True)
    shutil.rmtree(src)
    if p.returncode:
        sys.exit(p.returncode)
    grade(fixed, out)
    os.remove(fixed)
    return float(p.stdout.split()[-1])


# ---------- 지시서 읽기와 점검 ----------
def translate(d, lang):
    """지시서의 자막, 상단 박스, 클로징을 그 언어로 바꾼다."""
    for s in d["장면"]:
        s["자막"] = [[w, c[1]] for w, c in zip(s["자막_언어별"][lang], s["자막"])]
    d["상단"]["박스"] = d["상단"]["박스_언어별"][lang]
    d["클로징"]["문구"] = d["클로징"]["문구_언어별"][lang]
    d["클로징"]["가게이름"] = d["클로징"]["가게이름_언어별"][lang]
    name, ext = os.path.splitext(d["출력"])
    d["출력"] = f"{name}_{lang}{ext}"


def load(path, lang="ko"):
    d = json.load(open(path, encoding="utf-8"))
    if lang != "ko":
        translate(d, lang)
    base = os.path.join(os.path.dirname(os.path.abspath(path)), d["입력"].get("영상_폴더", ""))
    st = dict(text.STYLE)
    st.update({k: v for k, v in d.get("스타일", {}).items() if k in st})
    text.use(lang, st)
    sc = [s for s in d["장면"] if s.get("사용", True)]
    err, warn = [], []
    if not sc:
        err.append("사용할 장면이 없습니다. '장면'을 하나 이상 넣으세요")
    reviews = d["입력"].get("손님_감상평", [])
    for i, s in enumerate(sc + [d["클로징"]], 1):
        end = s is d["클로징"]
        tag = "클로징" if end else f"장면 {i}({s.get('역할', '')})"
        if "감상평_번호" in s:
            k = s["감상평_번호"]
            r = reviews[k - 1] if isinstance(k, int) and 1 <= k <= len(reviews) else ""
            if not r:
                err.append(f"{tag}: 손님_감상평 {k}번이 비어 있습니다. 실제 감상평을 넣거나 이 장면의 '사용'을 false로 바꾸세요")
            else:
                print(f"감상평 대조: \"{r}\" -> {' / '.join(c[0] for c in s['자막'])}")
        if not s.get("영상"):
            err.append(f"{tag}: 영상 파일 이름이 비어 있습니다")
            continue
        p = find(base, s["영상"])
        if not os.path.exists(p):
            err.append(f"{tag}: 영상을 찾을 수 없습니다 - {s['영상']}")
            continue
        s["_path"] = p
        s.setdefault("방식", "고정")
        s["_sec"] = s["초"] if end else round(sum(c[1] for c in s["자막"]), 3)
        s["시작"] = float(s.get("시작") or 0)
        s["끝"] = float(s.get("끝") or s["시작"] + s["_sec"])
        if s["방식"] not in MODES:
            err.append(f"{tag}: 방식은 {', '.join(MODES)} 중 하나여야 합니다")
        if s["끝"] > duration(p) + .15:
            err.append(f"{tag}: 끝 {s['끝']}초가 영상 길이 {duration(p):.1f}초보다 깁니다")
        if not end:
            for c, sec in s["자막"]:
                if sec < .75:
                    warn.append(f"{tag}: '{c}' {sec}초는 읽기에 짧습니다")
                if text.width(c, st["설명문구_크기"], st["설명문구_자간"]) > text.MAX_W * OW:
                    warn.append(f"{tag}: '{c}'가 화면보다 깁니다. 둘로 나누세요")
    words = [d["상단"].get("제목", ""), d["상단"].get("박스", ""), d["클로징"]["문구"], d["클로징"]["가게이름"]]
    words += [c[0] for s in sc for c in s["자막"]]
    for x in words:
        if re.search(r"[{}]", x):
            err.append(f"아직 채우지 않은 문구: {x}")
    for x in words:
        if re.search(r"최고|가장|유일|1위|100%|전부 국내산|무료|원조|\d+초|\d+분", x):
            warn.append(f"사실 확인 필요: {x}")
    for p in d["입력"].get("사장님_포인트", []):
        if p.get("내용") and not p.get("사실확인"):
            warn.append(f"사장님께 확인 전인 포인트: {p['내용']}")
    return d, sc, st, err, warn


def find(base, name):
    """업로드하면서 이름 앞에 8자리 문자와 -가 붙은 파일도 원래 이름으로 찾는다."""
    p = os.path.join(base, name)
    if os.path.exists(p) or not os.path.isdir(base):
        return p
    hit = [f for f in os.listdir(base) if re.fullmatch("[0-9a-f]{8}-" + re.escape(name), f, re.I)]
    return os.path.join(base, hit[0]) if len(hit) == 1 else p


def layers(d, sc, st):
    t, caps = 0, []
    for i, s in enumerate(sc):
        for c, sec in s["자막"]:
            caps.append((t, t + sec, c, s.get("자막위치"), i))
            t = round(t + sec, 3)
    return caps, t


def sheet(ims, path, cols=9, cw=230):
    ch = cw * OH // OW
    o = Image.new("RGB", (cw * cols, ch * ((len(ims) + cols - 1) // cols)))
    for i, im in enumerate(ims):
        o.paste(im.convert("RGB").resize((cw, ch)), (i % cols * cw, i // cols * ch))
    o.save(path)


def main():
    args = sys.argv[1:]
    only = args[args.index("--only") + 1] if "--only" in args else None
    lang = args[args.index("--lang") + 1] if "--lang" in args else "ko"
    path = next(a for a in args if a.endswith(".json"))
    d, sc, st, err, warn = load(path, lang)
    for x in dict.fromkeys(warn):
        print("확인:", x)
    if err:
        sys.exit("\n".join(["지시서를 고쳐야 합니다:"] + ["- " + x for x in err]))
    caps, E = layers(d, sc, st)
    T = round(E + d["클로징"]["초"], 3)
    print(f"장면 {len(sc)}개 + 클로징, 전체 {T}초")
    if "--check" in args:
        return
    here = os.path.dirname(os.path.abspath(path))
    hd = text.header(d["상단"].get("제목"), d["상단"].get("박스"), st)
    cl = text.closing(d["클로징"]["문구"], d["클로징"]["가게이름"], st)
    code = d.get("고유번호", {})
    if code.get("번호"):     # 번호는 클로징까지 계속 떠 있다
        mark = text.number(code["번호"])
        hd, cl = Image.alpha_composite(hd, mark), Image.alpha_composite(cl, mark)
    if "--preview" in args:
        out = []
        ims = [text.caption(c, b, st=st) for _, _, c, b, _ in caps]
        for (a, b, c, _, i), im in zip(caps + [(0, 0, "", None, -1)], ims + [cl]):
            s = d["클로징"] if i < 0 else sc[i]
            f = os.path.join(here, "확인_자막.png")
            run(ONE + ["-noautorotate", "-ss", f"{(s['시작'] + s['끝']) / 2:.4f}", "-i", s["_path"], "-map", "0:v:0", "-vf",
                       f"{fit(s['_path'], OW, OH)},scale={OW}:{OH}:flags=area", "-frames:v", "1", f])
            f = Image.open(f).convert("RGBA")
            out.append(Image.alpha_composite(f if i < 0 else Image.alpha_composite(f, hd), im))
        sheet(out, os.path.join(here, "확인_자막.png"))
        return print("확인_자막.png")
    out = os.path.join(here, d["출력"])
    if os.path.abspath(out) in [s["_path"] for s in sc + [d["클로징"]]]:
        sys.exit("출력 이름이 원본 영상과 같습니다. 출력 이름을 바꾸세요.")
    tmp = os.path.join(here, "_작업")
    os.makedirs(tmp, exist_ok=True)
    clips, todo = [], {}
    for i, s in enumerate(sc + [d["클로징"]], 1):
        key = {k: v for k, v in s.items() if k not in ("자막", "자막위치", "역할", "고르는_기준", "문구", "가게이름", "감상평_번호", "사용",
                                                   "자막_언어별", "문구_언어별", "가게이름_언어별")}
        p = os.path.join(tmp, hashlib.md5(json.dumps(key, sort_keys=True).encode()).hexdigest()[:12] + ".mp4")
        if not os.path.exists(p) or (only and str(i) in only.split(",")):
            todo.setdefault(p, (i, s))
        clips.append(p)

    def scene(p, i, s):
        z = make_clip(s, s["_path"], p + ".part.mp4", s["_sec"])
        os.replace(p + ".part.mp4", p)
        print(f"  {i}. {s.get('역할', '클로징')}: 확대 {z:.2f}" + ("  <- 화질이 떨어질 수 있음, 다른 구간 권장" if z > 1.9 else ""), flush=True)

    # 장면 하나에 메모리가 400MB 넘게 든다. CPU가 2개 이상인 서버에서만 환경변수로 늘린다.
    with ThreadPoolExecutor(int(os.environ.get("SCENES_AT_ONCE") or 1)) as pool:
        jobs = [pool.submit(scene, p, i, s) for p, (i, s) in todo.items()]
        try:
            for j in jobs:
                j.result()
        except BaseException:
            pool.shutdown(cancel_futures=True)     # 하나가 실패하면 남은 장면은 시작하지 않는다
            raise
    snd = d.get("소리", {})
    subprocess.run([sys.executable, os.path.join(HERE, "music.py"), str(T), f"{tmp}/music.wav"], check=True)
    siz = .35 if snd.get("지글지글") else 0
    vol = 1 if snd.get("배경음악", True) else 0
    # amix는 두 소리를 절반씩 섞으므로 두 배로 되돌린다. 그 동작을 끄는 normalize는 예전 ffmpeg에 없다.
    run(["-i", f"{tmp}/music.wav", "-stream_loop", "-1", "-i", os.path.join(HERE, "..", "assets", "sizzle.m4a"), "-filter_complex",
         f"[0]volume={vol}[m];[1]atrim=0:{T},asetpts=PTS-STARTPTS,volume={siz},afade=in:d=0.3,afade=out:st={E - .2:.3f}:d=0.6[s];"
         f"[m][s]amix=2,volume=2{',loudnorm=I=-15:TP=-1.5' if vol or siz else ''},aresample=48000[a]",
         "-map", "[a]", "-t", str(T), f"{tmp}/mix.wav"])
    # 자막은 바뀔 때마다 한 장씩, 클로징까지 순서대로 번호를 매긴다. 한 번에 한 장만 메모리에 올라간다.
    for i, (_a, _b, c, b, _i) in enumerate(caps):
        Image.alpha_composite(hd, text.caption(c, b, st=st)).save(f"{tmp}/자막{i:03d}.png")
    cl.save(f"{tmp}/자막{len(caps):03d}.png")
    at = [math.ceil((a - .001) * FPS - 1e-6) for a in [c[0] for c in caps] + [E]]
    when = "".join(f"+eq(N,{i})*{max(0, f)}" for i, f in enumerate(at))
    with open(f"{tmp}/clips.txt", "w", encoding="utf-8") as fp:
        fp.writelines(f"file '{os.path.basename(p)}'\n" for p in clips)
    # 길이는 trim으로 맞춘다. -frames:v를 쓰면 예전 ffmpeg가 영상이 끝날 때 소리까지 일찍 끊는다.
    fl = (f"[0:v]settb=1/{FPS},setpts=N,setsar=1[x];[1:v]settb=1/{FPS},setpts='0{when}'[c];"
          f"[x][c]overlay=0:0:eof_action=repeat,trim=end_frame={round(T * FPS)},format=yuv420p[v]")
    run(ONE + ["-f", "concat", "-i", f"{tmp}/clips.txt"] + ONE + ["-framerate", str(FPS), "-start_number", "0", "-i", f"{tmp}/자막%03d.png",
               "-i", f"{tmp}/mix.wav", "-filter_complex", fl, "-map", "[v]", "-map", "2:a",
               "-c:v", "libx264", *ONE, "-preset", "veryfast", "-rc-lookahead", "20", "-crf", "17", "-maxrate", "16M", "-bufsize", "24M",
               "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "aac", "-b:a", "192k",
               "-movflags", "+faststart", out])
    pics = []
    for t in [(a + b) / 2 for a, b, *_r in caps] + [T - .05]:
        run(ONE + ["-ss", f"{t:.3f}", "-i", out, "-frames:v", "1", f"{tmp}/f.png"])
        pics.append(Image.open(f"{tmp}/f.png").convert("RGB").resize((230, 230 * OH // OW)))
    sheet(pics, os.path.join(here, "확인_완성.png"))
    print("완성:", out)


if __name__ == "__main__":
    main()
