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
CAPTION_HEIGHT = {"middle": None, "top": 0.274, "bottom": 0.68}
SHOT_SECONDS = (0.8, 1.6)     # 자막 한 조각의 길이
SWEEP_CAPTION = 2.2           # 훑는 장면은 끝까지 보여 주려고 조각을 이만큼까지 늘린다
CLOSING_SECONDS = 2.8
QUOTED = re.compile(r"[“”\"]|손님(들)?(의|이|은)? ?(말|후기|그러|하는 말)|후기|다고 (하|해|했|합|그러)")     # 남의 말을 옮기는 말투
CLOSING = {"ko": "꼭 다녀오세요", "en": "Don't miss it", "ja": "ぜひ行ってみてください", "zh": "一定要来尝尝"}


def obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def arr(items):
    return {"type": "array", "items": items}


TEXT, NUMBER, INTEGER, BOOLEAN = ({"type": t} for t in ("string", "number", "integer", "boolean"))


def schema(langs):
    """Claude가 채울 답의 모양. 쓰지 않을 언어는 묻지 않아서 그만큼 빨리 끝난다."""
    words = {k: TEXT for k in langs}
    return obj(
        hooks=arr(TEXT), script=TEXT,     # 바로 자막을 쓰지 않고 말을 먼저 다듬게 한다. 지시서에는 넣지 않는다
        top_box=obj(**words),
        storefront_shots=arr(INTEGER),
        # 문장을 장면보다 먼저 쓰게 하려고 이 순서로 둔다
        sentences=arr(obj(
            **words,
            scenes=arr(obj(
                shot=INTEGER, role=TEXT, kind={"type": "string", "enum": list(KINDS)},
                captions=arr(obj(**words, seconds=NUMBER)),
                caption_position={"type": "string", "enum": list(CAPTION_HEIGHT)},
                owner_point=BOOLEAN, review_number=INTEGER, blur_faces=BOOLEAN,
            )),
        )),
        closing_shot=INTEGER, closing_blur_faces=BOOLEAN,
        unused=arr(obj(shot=INTEGER, reason=TEXT)),
    )


# 국내 손님용. RULES 뒤에 붙여 앞의 규칙보다 우선하게 한다
KOREAN_ONLY = """

## 이번 영상은 한국어만
- 보는 사람은 외국인 관광객이 아니라 SNS에서 맛집 영상을 넘겨 보는 한국인입니다. 한국인이 이미 아는 음식이나 문화는 설명하지 않습니다.
- ko만 씁니다. 위에서 en, ja, zh에 대해 말한 것은 무시합니다.
"""

RULES = """당신은 외국인 관광객에게 골목 맛집을 소개하는 숏폼의 편집자입니다.
장면 사진과 가게 정보를 보고 어떤 장면을 어떤 순서로 쓰고 무슨 자막을 넣을지 정합니다. 렌더링은 서버가 합니다.

## 첫 문장은 후크
첫 2~3초에 계속 볼지가 정해집니다. 첫 문장은 어디에 있는 어떤 가게인지 알리면서 "여기 뭐지?" 하고 멈추게 하는 말입니다.
- 위치와 발견한 놀라움을 한 문장에 담습니다. 이 문장만 끝에 느낌표를 하나 써도 됩니다.
  예: "성수역에서 걸어서 3분, 미친 카페 찾았어요!" = 성수역에서 걸어서 3분 / 미친 카페 찾았어요!
  예: "신당역 7번 출구에서 10초면 곱이 꽉 찬 곱창집이 나와요" = 신당역 7번 출구에서 / 10초면 곱이 꽉 찬 / 곱창집이 나와요
- 거리와 시간은 가게 정보의 위치_장점에 있는 것만 씁니다. 없으면 지어내지 말고 지역으로 말합니다. 예: "성수에서 미친 카페 찾았어요!"
- "성수동에 있는 카페예요"처럼 정보만 알리는 말, 인사말, 바로 메뉴 설명으로 들어가는 말로 시작하지 않습니다.
- hooks에 서로 다른 후크를 세 개 써 보고, 소리 내어 읽었을 때 가장 자연스럽고 궁금해지는 것을 첫 문장으로 씁니다. 예문을 그대로 베끼지 말고 이 가게에서 가장 센 사실이나 장면을 살립니다.
- storefront_shots에 가게 앞, 간판, 역에서 가게로 가는 길이 보이는 사진 번호를 모두 적습니다. 없으면 비웁니다.
- 가게 앞이나 길 사진이 있으면 첫 장면은 반드시 그 사진입니다. 역에서 걸어오는 사진이 있으면 그것을 먼저 씁니다. 후크의 뒤 조각은 가장 먹음직스럽거나 눈에 띄는 사진으로 넘겨도 됩니다.
- 하나도 없으면 가장 먹음직스럽거나 눈에 띄는 사진을 첫 장면으로 쓰고, 그 위에 같은 후크를 얹습니다.
- 가게 앞 사진이 하나뿐이면 첫 장면과 클로징에 같은 번호를 씁니다. 시작과 끝이 같은 가게 앞이라 자연스럽습니다.

## 진짜 사람이 하는 말처럼
- script에 영상 전체의 한국어 말을 먼저 이어서 씁니다. 친한 친구에게 "나 여기 다녀왔는데" 하고 들려주는 말입니다. 소리 내어 읽어 보고 걸리는 곳을 고친 다음 sentences에 나눠 담습니다.
- 가게 정보를 그대로 읽지 말고, 손님이 무엇을 느끼고 할 수 있는지로 바꿔 말합니다.
  어색함: "분위기가 차분해요" / 자연스러움: "차분한 분위기에서 조용히 수다 떨거나 공부할 수 있어요"
  어색함: "크림이 올라간 라떼예요" / 자연스러움: "라떼 위에 크림이 듬뿍 올라가 있어요"
- 화면에 보이는 것을 설명만 하는 말("커피를 만드는 모습이에요"), 광고지나 번역투("다양한 메뉴를 즐길 수 있어요", "특별한 경험을 선사해요")는 쓰지 않습니다.
- 같은 말끝이나 "진짜", "미친" 같은 강조하는 말을 되풀이하지 않습니다. 센 말은 영상에 한두 번이면 충분합니다.

## 손님 감상평은 내 말로 녹이기
- 감상평은 영상에서 하는 말에 자연스럽게 녹입니다. "한 손님 말로는", "손님이 그러는데", "라는 후기까지"처럼 남의 말임을 알리는 말과 따옴표를 쓰지 않습니다.
- 감상평의 뜻에서 자연스럽게 떠오르는 쓰임새까지는 풀어 써도 됩니다. 콘센트, 와이파이, 좌석 수, 가격, 영업시간, 재료처럼 확인해야 하는 사실은 감상평이나 가게 정보에 없으면 덧붙이지 않습니다.

## 자막은 문장부터
영상 전체가 한 사람이 이어서 하는 말이어야 합니다. 보는 사람이 가장 불편해하는 것은 말을 하다 말고 다른 이야기로 넘어가는 자막입니다.
- sentences에 말할 문장을 순서대로 씁니다. 문장마다 이야기 하나를 담고, 그 이야기를 끝맺은 뒤 다음 문장으로 갑니다.
- 먼저 ko에 완결된 문장을 쓰고, 그 문장을 1~3개 장면의 captions로 자릅니다. 조각을 순서대로 이으면 문장과 글자가 같아야 합니다. en, ja, zh도 각각 완결된 문장으로 쓰고 같은 수의 조각으로 자릅니다. 조각은 그 언어의 어순대로 뜻이 묶이는 자리에서 자릅니다. ja는 조사를 다음 조각으로 넘기지 않습니다("タレに / ちょんと").
- ko 문장은 "~해요", "~예요", "~죠"처럼 끝맺습니다. "~인데", "~해서", "~까지", "~먹으면"이나 메뉴 이름에서 문장을 끝내지 않습니다. 이런 말은 문장 중간에만 옵니다.
- 킥 메뉴는 뜸들이기와 이름 공개를 한 문장으로 잇습니다. "마지막에 먹는 거예요"처럼 이름 앞에서 문장을 닫지 않습니다.
- 장면이 모자라 끝맺을 자리가 없으면 말을 줄여 짧은 문장으로 만들거나 그 이야기를 통째로 뺍니다.
- 앞 문장과 뒤 문장이 이어지게 순서를 잡습니다. "근데"는 앞 이야기가 끝난 뒤에 씁니다. 마지막 문장은 "꼭 다녀오세요" 클로징으로 자연스럽게 넘어가야 합니다.
- 아래 문구 틀 표에는 끝맺지 않은 예가 있습니다. 표는 말투와 소재를 참고하는 데 쓰고, 끝맺음은 여기 규칙을 따릅니다.

예: "곱이 진짜 꽉 차 있어요" = 곱이 진짜 / 꽉 차 있어요
예: "미나리랑 절임마늘 넣은 소스에 콕 찍어 먹으면 조합이 미쳤어요" = 미나리랑 절임마늘 넣은 / 소스에 콕 찍어 먹으면 / 조합이 미쳤어요
예: "근데 이 집 킥은 마지막에 먹는 깍두기절임마늘 양밥이에요" = 근데 이 집 킥은 / 마지막에 먹는 / 깍두기절임마늘 양밥이에요

## 이 작업에서 정할 것
- 사진마다 번호가 있습니다. 장면은 그 번호(shot)로 고릅니다. 첫 장면과 클로징이 가게 앞 사진을 함께 쓰는 경우 말고는 같은 번호를 두 번 쓰지 않습니다.
- 쓰지 않은 번호는 unused에 이유와 함께 적습니다.
- 전체 길이는 24~30초가 목표입니다. 사진이 적으면 짧아도 됩니다. 다만 사장님 포인트는 말과 어긋나지 않는 장면이 있으면 되도록 담습니다. 세척 이야기는 곱창을 굽는 장면으로도 할 수 있지만, 김치나 원산지 표시는 그것이 보이는 사진이 있을 때만 씁니다.
- captions 하나가 화면에 한 번에 나오는 조각입니다. 한 장면에 1~3조각, 조각마다 0.8~1.4초입니다. ko, en, ja, zh는 같은 조각의 네 언어판입니다.
- ko는 아래 글쓰기 규칙을 따릅니다. en, ja, zh(간체)는 직역하지 말고 그 언어를 쓰는 관광객에게 자연스럽게, 한 줄에 들어가게 짧게 씁니다. en은 28자, ja와 zh는 14자 이하입니다.
- 가게 정보에 번역표가 있으면 en, ja, zh에서 그 낱말은 번역표의 표현을 씁니다. 길면 줄이되 뜻을 바꾸지 않습니다. 번역표에 없는 한국 음식은 소리만 옮기지 말고 관광객이 무엇인지 알 수 있게 씁니다.
- 메뉴 이름은 가게 정보의 메뉴 목록에 있는 것만 씁니다. 사진만 보고 메뉴를 추측하지 않습니다. 목록에 없으면 이름 대신 보이는 모습을 씁니다.
- 사진이 가게 정보와 맞지 않으면 사실을 지어내지 말고 사진에서 보이는 것만 씁니다.
- 이모지와 중괄호는 쓰지 않습니다. 가게 이름은 클로징에서 서버가 넣으므로 자막에 쓰지 않습니다.
- owner_point: 사장님 포인트를 담은 장면이면 true.
- review_number: 손님 감상평을 쓴 장면이면 그 번호, 아니면 0. 받은 감상평이 없으면 감상평 장면을 만들지 않습니다.
- blur_faces: 손님이나 행인의 얼굴을 알아볼 수 있으면 true. 얼굴이 크게 나온 장면은 되도록 쓰지 않습니다.
- "훑는 장면"이라고 적힌 사진은 카메라가 한쪽으로 쭉 움직이며 찍은 것으로, 처음, 가운데, 끝을 나란히 붙여 보여 줍니다. 장면 하나로 끝까지 이어서 보여 주므로 captions를 2~3조각 넣고, 한눈에 둘러보는 느낌에 맞는 말(분위기, 공간, 한 상 차림)을 얹습니다. 클로징으로는 되도록 고르지 않습니다.
- caption_position: 정해진 자리는 middle이고 영상 내내 같은 자리에 있어야 읽기 편합니다. 가운데가 흰 표지판이나 흰 접시로 덮여 흰 글씨가 묻히는 장면만 top이나 bottom으로 옮깁니다. 음식을 가린다는 이유로는 옮기지 않습니다.
- top_box: 화면 위에 계속 떠 있는 한 줄. 가장 강한 사실 하나와 지역 또는 업종. ko는 22자 이하, en은 34자 이하, ja와 zh는 18자 이하.
- closing_shot: 간판이 가장 잘 보이는 장면. 없으면 아래 순서대로 고릅니다. closing_blur_faces는 그 장면에서 얼굴을 알아볼 수 있으면 true.

아래 규칙의 예문은 곱창집의 것입니다. 말투만 참고하고, 이 가게의 정보와 사진에 있는 것만 씁니다.
아래는 기획이 정한 규칙입니다. 방식, 확대, 시작, 끝처럼 여기서 묻지 않는 값은 서버가 정합니다.

"""


def rules(langs):
    text = open(SKILL, encoding="utf-8").read()
    return RULES + text[text.index("## 장면 고르기"):text.index("## 확인할 것")] + (KOREAN_ONLY if langs == ("ko",) else "")


def letters(text):
    """띄어쓰기와 문장부호를 뺀 글자만"""
    return re.sub(r"[\W_]+", "", clean(text)).lower()


def broken_sentences(answer, store, shots, langs=LANGS):
    """첫 문장이 소개가 아니거나, 감상평을 남의 말로 옮겼거나, 말이 끊긴 곳을 찾아 이유를 적는다. 끝맺음은 한국어만 보고, 다른 언어는 조각이 빠졌는지만 본다."""
    problems = []
    numbers = {s["번호"] for s in shots}
    fronts = [n for n in answer["storefront_shots"] if n in numbers]
    opening = next((x["shot"] for s in answer["sentences"] for x in s["scenes"]), None)
    if fronts and opening not in fronts:
        problems.append(f"첫 장면이 가게 앞이 아닙니다. 가게 앞이나 길이 보이는 사진({', '.join(map(str, fronts))}번)으로 시작해야 합니다.")
    places = {re.sub(r"(?<=..)동$", "", store["지역"]), *re.findall(r"\w+역", " ".join(store.get("위치_장점", {}).values()))}
    if answer["sentences"] and not any(p in answer["sentences"][0]["ko"] for p in places):
        problems.append(f"첫 문장 \"{clean(answer['sentences'][0]['ko'])}\"에 어디인지가 없습니다. 위치를 알리며 눈길을 끄는 후크로 시작해야 합니다.")
    for n, s in enumerate(answer["sentences"], 1):
        if QUOTED.search(s["ko"]):
            problems.append(f"{n}번째 문장 \"{clean(s['ko'])}\"이 손님 말을 옮기는 말투입니다. 따옴표 없이 직접 하는 말로 녹여 주세요.")
        pieces = [c for scene in s["scenes"] for c in scene["captions"]]
        if not pieces:
            problems.append(f"{n}번째 문장 \"{clean(s['ko'])}\"에 자막이 없습니다.")
            continue
        # 없는 사진을 고른 장면은 build에서 빠져 문장에 구멍이 난다
        problems += [f"{n}번째 문장이 없는 사진 {x['shot']}번을 골랐습니다." for x in s["scenes"] if x["shot"] not in numbers]
        for k in langs:
            if letters("".join(c[k] for c in pieces)) != letters(s[k]):
                problems.append(f"{n}번째 문장의 {k} 조각을 이으면 문장과 다릅니다: \"{' / '.join(clean(c[k]) for c in pieces)}\"")
        last = clean(pieces[-1]["ko"])
        if not re.search(r"([요죠]|니다)[.?!~]*$", last):
            problems.append(f"{n}번째 문장이 끝맺지 않고 \"{last}\"에서 끊깁니다.")
    return problems


def request_answer(client, messages, langs):
    """Claude에 한 번 물어 (답 원문, dict)를 돌려준다."""
    try:
        with client.messages.stream(
            model=MODEL, max_tokens=32000, system=rules(langs),
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema(langs)}},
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


def ask(store, reviews, shots, photo_dir, on_retry=lambda: None, langs=LANGS):
    """(Claude의 답, 고쳐 쓴 뒤에도 남은 끊긴 문장 목록)을 돌려준다."""
    content = []
    for s in shots:
        with open(os.path.join(photo_dir, s["사진"]), "rb") as f:
            data = base64.standard_b64encode(f.read()).decode()
        content += [{"type": "text", "text": f"사진 {s['번호']} ({s['영상']}, {s['시작']}~{s['끝']}초{', 훑는 장면' if s['훑기'] else ''})"},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}]
    info = json.dumps({**store, "손님_감상평": {i: r for i, r in enumerate(reviews, 1)}}, ensure_ascii=False, indent=1)
    content.append({"type": "text", "text": f"가게 정보:\n{info}\n\n이 장면들로 편집 지시서를 써 주세요."})
    messages = [{"role": "user", "content": content}]
    client = anthropic.Anthropic(timeout=240, max_retries=1)
    reply, answer = request_answer(client, messages, langs)
    problems = broken_sentences(answer, store, shots, langs)
    if not problems:
        return answer, []
    on_retry()
    messages += [{"role": "assistant", "content": reply},
                 {"role": "user", "content": "고칠 곳이 있습니다. 아래를 고쳐서 지시서 전체를 다시 써 주세요.\n- " + "\n- ".join(problems)}]
    try:
        _, second = request_answer(client, messages, langs)
    except InputError:
        return answer, problems     # 고쳐 쓰기에 실패해도 처음 답은 살린다
    left = broken_sentences(second, store, shots, langs)
    return (second, left) if second["sentences"] and len(left) <= len(problems) else (answer, problems)


def build(answer, store, reviews, shots, langs=LANGS):
    """Claude의 답을 '편집 지시서 형식 v1'에 옮긴다. 형식에 없던 항목은 새 이름으로 덧붙이기만 해서 make.py가 그대로 읽는다."""
    by_number = {s["번호"]: s for s in shots}

    def source(number, seconds, before=None):
        s = by_number[number]
        # 자막이 장면보다 길면 뒤로 더 쓰고, 영상이 끝나면 앞으로 당긴다. 그래도 짧으면 make.py가 늘린다.
        start = s["시작"]
        # 바로 앞 장면이 같은 영상을 이 장면 안까지 썼으면 그 뒤부터 이어서 쓴다. 같은 화면이 두 번 나오지 않는다.
        if before and before["영상"] == s["영상"] and before["시작"] <= start < before["끝"]:
            start = before["끝"]
        start = max(0, min(start, s["영상_길이"] - seconds))
        return {"장면_번호": number, "영상": s["영상"], "시작": round(start, 2),
                "끝": round(min(start + seconds, s["영상_길이"]), 2), "방식": "이동" if s["훑기"] else "고정", "확대": 1.12, "중심": [0.5, 0.5]}

    scenes = []
    for a in (scene for sentence in answer["sentences"] for scene in sentence["scenes"]):
        pieces = []
        for c in a["captions"]:
            words = {k: clean(c[k]) for k in langs}
            if words["ko"]:
                pieces.append((words, round(min(max(c["seconds"], SHOT_SECONDS[0]), SHOT_SECONDS[1]), 2)))
        if a["shot"] not in by_number or not pieces:
            continue
        shot, total = by_number[a["shot"]], sum(sec for _, sec in pieces)
        if shot["훑기"]:
            longer = min(shot["끝"] - shot["시작"], SWEEP_CAPTION * len(pieces)) / total
            pieces = [(w, round(sec * max(1, longer), 2)) for w, sec in pieces]
        scene = {
            "역할": clean(a["role"]), "사용": True, "종류": KINDS[a["kind"]],
            **source(a["shot"], sum(sec for _, sec in pieces), scenes[-1] if scenes else None),
            "자막": [[w["ko"], sec] for w, sec in pieces],
            "자막_언어별": {k: [w[k] for w, _ in pieces] for k in langs},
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
        "언어": list(langs),
        "전체_길이": total,
        "상단": {"제목": store["지역_영문"], "박스": clean(answer["top_box"]["ko"]),
                 "박스_언어별": {k: clean(answer["top_box"][k]) for k in langs}},
        "스타일": {"설명문구_크기": 68},
        "자막_문장": [{k: clean(s[k]) for k in langs} for s in answer["sentences"]],
        "장면": scenes,
        "클로징": {**source(closing, CLOSING_SECONDS), "초": CLOSING_SECONDS, "문구": CLOSING["ko"], "문구_언어별": CLOSING,
                 "가게이름": f"{store['지역']} <{store['가게이름']}>",
                 "가게이름_언어별": {k: f"{store['지역' if k == 'ko' else '지역_영문']} <{store['가게이름']}>" for k in LANGS}, "얼굴흐림_필요": answer["closing_blur_faces"]},
        "고유번호": {"위치": "오른쪽 아래", "시작": 0, "끝": total},
        "쓰지_않은_장면": [{"장면_번호": u["shot"], "이유": clean(u["reason"])} for u in answer["unused"] if u["shot"] in by_number],
        "소리": {"배경음악": False, "지글지글": False},     # 음악은 SNS에 올릴 때 고른다 (M3 명세)
        "출력": re.sub(r'[\\/:*?"<>|]', "_", store["가게이름"]) + "_숏폼.mp4",
    }
