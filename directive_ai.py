"""장면 사진과 가게 정보를 Claude에 보내 편집 지시서를 받는다.

자막이 말하다 말고 끊기지 않도록, Claude는 완결된 문장을 먼저 쓰고 그 문장을 장면에 나눠 담는다.
돌아온 답에서 끊긴 문장이 보이면 한 번 고쳐 쓰게 한다.

글쓰기 규칙은 캡션 스킬(SKILL.md)에서 그대로 읽는다. 기획이 스킬을 고치면 코드 수정 없이 반영된다.
Claude는 장면 번호와 문구만 고르고, 파일 이름과 시각은 코드가 채운다.
"""
import base64
import json
import os
import re
import anthropic
from common import InputError, clean

SKILL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skill_extracted", "matjip-bold-shortform", "SKILL.md")
MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
LANGS = ("ko", "en", "ja", "zh")
KINDS = {"food": "음식", "exterior": "가게 전경", "interior": "내부", "people": "사람", "other": "기타"}
PLACES = {"top_left": "왼쪽 위", "top_right": "오른쪽 위", "bottom_left": "왼쪽 아래", "bottom_right": "오른쪽 아래"}
CAPTION_HEIGHT = {"middle": None, "top": 0.274, "bottom": 0.68}
SHOT_SECONDS = (0.8, 1.6)     # 자막 한 조각의 길이
CLOSING_SECONDS = 2.8


def obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def arr(items):
    return {"type": "array", "items": items}


TEXT, NUMBER, INTEGER, BOOLEAN = ({"type": t} for t in ("string", "number", "integer", "boolean"))
SCHEMA = obj(
    top_box=TEXT,
    # 문장을 장면보다 먼저 쓰게 하려고 이 순서로 둔다
    sentences=arr(obj(
        ko=TEXT, en=TEXT, ja=TEXT, zh=TEXT,
        scenes=arr(obj(
            shot=INTEGER, role=TEXT, kind={"type": "string", "enum": list(KINDS)},
            captions=arr(obj(ko=TEXT, en=TEXT, ja=TEXT, zh=TEXT, seconds=NUMBER)),
            caption_position={"type": "string", "enum": list(CAPTION_HEIGHT)},
            owner_point=BOOLEAN, review_number=INTEGER, blur_faces=BOOLEAN,
        )),
    )),
    closing_shot=INTEGER,
    unused=arr(obj(shot=INTEGER, reason=TEXT)),
    code_position={"type": "string", "enum": list(PLACES)},
)

RULES = """당신은 외국인 관광객에게 골목 맛집을 소개하는 숏폼의 편집자입니다.
장면 사진과 가게 정보를 보고 어떤 장면을 어떤 순서로 쓰고 무슨 자막을 넣을지 정합니다. 렌더링은 서버가 합니다.

## 자막은 문장부터
영상 전체가 한 사람이 이어서 하는 말이어야 합니다. 보는 사람이 가장 불편해하는 것은 말을 하다 말고 다른 이야기로 넘어가는 자막입니다.
- sentences에 말할 문장을 순서대로 씁니다. 문장마다 이야기 하나를 담고, 그 이야기를 끝맺은 뒤 다음 문장으로 갑니다.
- 먼저 ko에 완결된 문장을 쓰고, 그 문장을 1~3개 장면의 captions로 자릅니다. 조각을 순서대로 이으면 문장과 글자가 같아야 합니다. en, ja, zh도 각각 완결된 문장으로 쓰고 같은 수의 조각으로 자릅니다. 조각은 그 언어의 어순대로 자릅니다.
- ko 문장은 "~해요", "~예요", "~죠"처럼 끝맺습니다. "~인데", "~해서", "~까지", "~먹으면"이나 메뉴 이름에서 문장을 끝내지 않습니다. 이런 말은 문장 중간에만 옵니다. 손님 감상평 문장은 따옴표를 닫으며 끝나도 됩니다.
- 장면이 모자라 끝맺을 자리가 없으면 말을 줄여 짧은 문장으로 만들거나 그 이야기를 통째로 뺍니다.
- 앞 문장과 뒤 문장이 이어지게 순서를 잡습니다. "근데"는 앞 이야기가 끝난 뒤에 씁니다. 마지막 문장은 "꼭 다녀오세요" 클로징으로 자연스럽게 넘어가야 합니다.
- 아래 문구 틀 표에는 끝맺지 않은 예가 있습니다. 표는 말투와 소재를 참고하는 데 쓰고, 끝맺음은 여기 규칙을 따릅니다.

예: "곱이 진짜 꽉 차 있어요" = 곱이 진짜 / 꽉 차 있어요
예: "미나리랑 절임마늘 넣은 소스에 콕 찍어 먹으면 조합이 미쳤어요" = 미나리랑 절임마늘 넣은 / 소스에 콕 찍어 먹으면 / 조합이 미쳤어요
예: "근데 이 집 킥은 마지막에 먹는 깍두기절임마늘 양밥이에요" = 근데 이 집 킥은 / 마지막에 먹는 / 깍두기절임마늘 양밥이에요

## 이 작업에서 정할 것
- 사진마다 번호가 있습니다. 장면은 그 번호(shot)로 고릅니다. 같은 번호를 두 번 쓰지 않습니다. 클로징에 쓴 번호도 마찬가지입니다. 사진이 모자랄 때만 다시 씁니다.
- 쓰지 않은 번호는 unused에 이유와 함께 적습니다.
- 전체 길이는 24~30초가 목표입니다. 사진이 적으면 억지로 늘리지 말고 짧게 만듭니다.
- captions 하나가 화면에 한 번에 나오는 조각입니다. 한 장면에 1~3조각, 조각마다 0.8~1.4초입니다. ko, en, ja, zh는 같은 조각의 네 언어판입니다.
- ko는 아래 글쓰기 규칙을 따릅니다. en, ja, zh(간체)는 직역하지 말고 그 언어를 쓰는 관광객에게 자연스럽게, 한 줄에 들어가게 짧게 씁니다. en은 28자, ja와 zh는 14자 이하입니다.
- 가게 정보에 번역표가 있으면 en, ja, zh에서 그 낱말은 번역표의 표현을 씁니다. 길면 줄이되 뜻을 바꾸지 않습니다. 번역표에 없는 한국 음식은 소리만 옮기지 말고 관광객이 무엇인지 알 수 있게 씁니다.
- 메뉴 이름은 가게 정보의 메뉴 목록에 있는 것만 씁니다. 사진만 보고 메뉴를 추측하지 않습니다. 목록에 없으면 이름 대신 보이는 모습을 씁니다.
- 사진이 가게 정보와 맞지 않으면 사실을 지어내지 말고 사진에서 보이는 것만 씁니다.
- 이모지와 중괄호는 쓰지 않습니다. 가게 이름은 클로징에서 서버가 넣으므로 자막에 쓰지 않습니다.
- owner_point: 사장님 포인트를 담은 장면이면 true.
- review_number: 손님 감상평을 쓴 장면이면 그 번호, 아니면 0. 받은 감상평이 없으면 감상평 장면을 만들지 않습니다.
- blur_faces: 손님이나 행인의 얼굴을 알아볼 수 있으면 true. 얼굴이 크게 나온 장면은 되도록 쓰지 않습니다.
- caption_position: 보통 middle. 가운데가 흰 표지판이나 접시라 글씨가 안 읽히면 top이나 bottom.
- top_box: 화면 위에 계속 떠 있는 한 줄. 가장 강한 사실 하나와 지역 또는 업종. 22자 이하.
- closing_shot: 간판이 가장 잘 보이는 장면. 없으면 아래 순서대로 고릅니다.
- code_position: 고유번호를 넣을 자리. 자막, 음식, 간판을 가장 덜 가리는 구석.

아래는 기획이 정한 규칙입니다. 방식, 확대, 시작, 끝처럼 여기서 묻지 않는 값은 서버가 정합니다.

"""


def rules():
    text = open(SKILL, encoding="utf-8").read()
    return RULES + text[text.index("## 장면 고르기"):text.index("## 확인할 것")]


def letters(text):
    """띄어쓰기와 문장부호를 뺀 글자만"""
    return re.sub(r"[\W_]+", "", clean(text)).lower()


def broken_sentences(answer, shots):
    """말이 끊긴 문장을 찾아 이유를 적는다. 끝맺음은 한국어만 보고, 다른 언어는 조각이 빠졌는지만 본다."""
    problems = []
    numbers = {s["번호"] for s in shots}
    for n, s in enumerate(answer["sentences"], 1):
        pieces = [c for scene in s["scenes"] for c in scene["captions"]]
        if not pieces:
            problems.append(f"{n}번째 문장 \"{clean(s['ko'])}\"에 자막이 없습니다.")
            continue
        # 없는 사진을 고른 장면은 build에서 빠져 문장에 구멍이 난다
        problems += [f"{n}번째 문장이 없는 사진 {x['shot']}번을 골랐습니다." for x in s["scenes"] if x["shot"] not in numbers]
        for k in LANGS:
            if letters("".join(c[k] for c in pieces)) != letters(s[k]):
                problems.append(f"{n}번째 문장의 {k} 조각을 이으면 문장과 다릅니다: \"{' / '.join(clean(c[k]) for c in pieces)}\"")
        last = clean(pieces[-1]["ko"])
        if not re.search(r"([요죠]|니다)[.?!~]*[”\"]?$|[”\"]$", last):
            problems.append(f"{n}번째 문장이 끝맺지 않고 \"{last}\"에서 끊깁니다.")
    return problems


def request_answer(client, messages):
    """Claude에 한 번 물어 (답 원문, dict)를 돌려준다."""
    try:
        with client.messages.stream(
            model=MODEL, max_tokens=32000, system=rules(),
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=messages,
        ) as stream:
            reply = stream.get_final_message()
    except anthropic.AuthenticationError:
        raise InputError("Claude API 키가 올바르지 않습니다. 서버의 ANTHROPIC_API_KEY를 확인해 주세요.")
    except anthropic.RateLimitError:
        raise InputError("Claude 사용 한도에 걸렸습니다. 잠시 후 다시 시도해 주세요.")
    except anthropic.APIStatusError as e:
        raise InputError(f"Claude가 요청을 처리하지 못했습니다 ({e.status_code}): {e.message}")
    except anthropic.APIConnectionError:
        raise InputError("Claude에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.")
    if reply.stop_reason != "end_turn":
        raise InputError(f"Claude가 지시서를 끝까지 쓰지 못했습니다 ({reply.stop_reason}). 다시 시도해 주세요.")
    return reply.content, json.loads("".join(b.text for b in reply.content if b.type == "text"))


def ask(store, reviews, shots, photo_dir, on_retry=lambda: None):
    """(Claude의 답, 고쳐 쓴 뒤에도 남은 끊긴 문장 목록)을 돌려준다."""
    content = []
    for s in shots:
        with open(os.path.join(photo_dir, s["사진"]), "rb") as f:
            data = base64.standard_b64encode(f.read()).decode()
        content += [{"type": "text", "text": f"사진 {s['번호']} ({s['영상']}, {s['시작']}~{s['끝']}초)"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}]
    info = json.dumps({**store, "손님_감상평": {i: r for i, r in enumerate(reviews, 1)}}, ensure_ascii=False, indent=1)
    content.append({"type": "text", "text": f"가게 정보:\n{info}\n\n이 장면들로 편집 지시서를 써 주세요."})
    messages = [{"role": "user", "content": content}]
    client = anthropic.Anthropic(timeout=240, max_retries=1)
    reply, answer = request_answer(client, messages)
    problems = broken_sentences(answer, shots)
    if not problems:
        return answer, []
    on_retry()
    messages += [{"role": "assistant", "content": reply},
                 {"role": "user", "content": "말이 끊기는 곳이 있습니다. 아래를 고쳐서 지시서 전체를 다시 써 주세요.\n- " + "\n- ".join(problems)}]
    try:
        _, second = request_answer(client, messages)
    except InputError:
        return answer, problems     # 고쳐 쓰기에 실패해도 처음 답은 살린다
    left = broken_sentences(second, shots)
    return (second, left) if second["sentences"] and len(left) <= len(problems) else (answer, problems)


def build(answer, store, reviews, shots):
    """Claude의 답을 '편집 지시서 형식 v1'에 옮긴다. 형식에 없던 항목은 새 이름으로 덧붙이기만 해서 make.py가 그대로 읽는다."""
    by_number = {s["번호"]: s for s in shots}

    def source(number, seconds):
        s = by_number[number]
        # 자막이 장면보다 길면 뒤로 더 쓰고, 영상이 끝나면 앞으로 당긴다. 그래도 짧으면 make.py가 늘린다.
        start = max(0, min(s["시작"], s["영상_길이"] - seconds))
        return {"장면_번호": number, "영상": s["영상"], "시작": round(start, 2),
                "끝": round(min(start + seconds, s["영상_길이"]), 2), "방식": "고정", "확대": 1.12, "중심": [0.5, 0.5]}

    scenes = []
    for a in (scene for sentence in answer["sentences"] for scene in sentence["scenes"]):
        pieces = []
        for c in a["captions"]:
            words = {k: clean(c[k]) for k in LANGS}
            if words["ko"]:
                pieces.append((words, round(min(max(c["seconds"], SHOT_SECONDS[0]), SHOT_SECONDS[1]), 2)))
        if a["shot"] not in by_number or not pieces:
            continue
        scene = {
            "역할": clean(a["role"]), "사용": True, "종류": KINDS[a["kind"]],
            **source(a["shot"], sum(sec for _, sec in pieces)),
            "자막": [[w["ko"], sec] for w, sec in pieces],
            "자막_언어별": {k: [w[k] for w, _ in pieces] for k in LANGS},
            "강조": a["owner_point"], "얼굴흐림_필요": a["blur_faces"],
        }
        if CAPTION_HEIGHT[a["caption_position"]]:
            scene["자막위치"] = CAPTION_HEIGHT[a["caption_position"]]
        if 1 <= a["review_number"] <= len(reviews):
            scene["감상평_번호"] = a["review_number"]
        scenes.append(scene)
    if not scenes:
        raise InputError("Claude가 쓸 만한 장면을 고르지 못했습니다. 다른 영상으로 다시 시도해 주세요.")

    closing = answer["closing_shot"] if answer["closing_shot"] in by_number else shots[-1]["번호"]
    total = round(sum(sec for s in scenes for _, sec in s["자막"]) + CLOSING_SECONDS, 1)
    return {
        "지시서": f"맛집 숏폼 편집 지시서 v1 - {store['가게이름']}",
        "입력": {**{k: v for k, v in store.items() if k != "번역표"}, "손님_감상평": reviews, "영상_폴더": "영상"},
        "언어": list(LANGS),
        "전체_길이": total,
        "상단": {"제목": store["지역_영문"], "박스": clean(answer["top_box"])},
        "스타일": {"설명문구_크기": 68},
        "자막_문장": [{k: clean(s[k]) for k in LANGS} for s in answer["sentences"]],
        "장면": scenes,
        "클로징": {**source(closing, CLOSING_SECONDS), "초": CLOSING_SECONDS, "문구": "꼭 다녀오세요",
                 "가게이름": f"{store['지역']} <{store['가게이름']}>"},
        "고유번호": {"위치": PLACES[answer["code_position"]], "시작": 0, "끝": total},
        "쓰지_않은_장면": [{"장면_번호": u["shot"], "이유": clean(u["reason"])} for u in answer["unused"] if u["shot"] in by_number],
        "소리": {"배경음악": True, "지글지글": False},
        "출력": f"{store['가게이름']}_숏폼.mp4",
    }
