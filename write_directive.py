"""내부용 작업 하나를 처리한다: 장면 나누기 -> Claude -> 편집 지시서. internal.py가 작업마다 따로 띄운다.
사용: python3 write_directive.py <작업 폴더>"""
import json
import os
import subprocess
import sys
from common import InputError, save_status
from directive_ai import LANGS, ask, build
from shots import find_shots

MAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skill_extracted", "matjip-bold-shortform", "scripts", "make.py")


def main(job_dir):
    with open(os.path.join(job_dir, "job.json"), encoding="utf-8") as f:
        job = json.load(f)
    store, reviews = job["store"], job["reviews"]
    langs = tuple(job.get("languages", LANGS))
    photos = os.path.join(job_dir, "사진")
    save_status(job_dir, state="running", step="장면을 나누는 중")
    shots = find_shots(job["videos"], os.path.join(job_dir, "영상"), photos)
    save_status(job_dir, state="running", step=f"Claude가 장면 {len(shots)}개를 보고 지시서를 쓰는 중")
    answer, broken = ask(store, reviews, shots, photos,
                         on_retry=lambda: save_status(job_dir, state="running", step="어색한 곳이 있어 Claude가 고쳐 쓰는 중"), langs=langs)
    directive = build(answer, store, reviews, shots, langs)
    faces = [str(i) for i, s in enumerate(directive["장면"], 1) if s["얼굴흐림_필요"]]
    faces += ["클로징"] if directive["클로징"]["얼굴흐림_필요"] else []
    path = os.path.join(job_dir, "directive.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(directive, f, ensure_ascii=False, indent=2)
    # 영상으로 만들 수 있는 지시서인지 make.py의 점검을 그대로 돌린다
    check = subprocess.run([sys.executable, MAKE, path, "--check"], capture_output=True, text=True)
    notes = [f"고칠 곳: {x}" for x in broken]
    if faces:
        notes.append(f"얼굴을 흐려야 하는 장면: {', '.join(faces)}. 아직 자동으로 흐려지지 않으니 올리기 전에 확인해 주세요.")
    notes += [x for x in (check.stdout + check.stderr).splitlines() if x.startswith(("확인:", "- "))]
    save_status(job_dir, state="done", shots=shots, directive=directive, renderable=check.returncode == 0, notes=notes)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except InputError as e:
        save_status(sys.argv[1], state="failed", error=str(e))
