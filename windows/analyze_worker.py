"""코드담기의 코드 분석 작업 (따로 실행되는 프로세스).

사용: python analyze_worker.py <음원 또는 영상 파일> <결과.json>

ffmpeg 로 소리만 꺼내 코드 엔진(chordengine)에 넣고, 결과를 JSON 으로 저장합니다.
BTC 모델(torch)을 쓸 수 없으면 예전 방식(템플릿)으로 분석합니다.
진행 상황은 표준 출력에 "STAGE <설명>" 줄로 알립니다.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 배포 zip 에서는 chordengine 이 같은 폴더에, 저장소에서는 ../engine 에 있습니다.
for cand in (HERE, HERE.parent / "engine"):
    if (cand / "chordengine").is_dir():
        sys.path.insert(0, str(cand))
        break

SR = 22050


def stage(text):
    print("STAGE " + text, flush=True)


def ffmpeg_exe():
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def decode(path, sr=SR):
    import numpy as np

    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    cmd = [ffmpeg_exe(), "-v", "error", "-nostdin", "-i", path, "-vn", "-ac", "1", "-ar", str(sr),
           "-f", "f32le", "-"]
    p = subprocess.run(cmd, capture_output=True, creationflags=flags)
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError("소리를 읽지 못했습니다: " + p.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


def main():
    if len(sys.argv) != 3:
        print("usage: analyze_worker.py <media> <out.json>", file=sys.stderr)
        sys.exit(2)
    src, out = sys.argv[1], sys.argv[2]
    t0 = time.time()
    stage("소리 읽는 중")
    y = decode(src)
    stage("분석 프로그램 준비 중")
    from chordengine import analyze

    engine = "btc" if analyze.btc_available() else "classic"
    stage("코드 분석 중")
    try:
        result = analyze.analyze_signal(y, SR, backend=engine)
    except Exception as e:  # 모델 파일을 못 받는 등: 예전 방식으로라도 분석
        if engine != "btc":
            raise
        print(f"BTC 실패, 예전 방식으로 분석: {e}", file=sys.stderr)
        engine = "classic"
        result = analyze.analyze_signal(y, SR, backend="classic")
    data = result.to_dict()
    data["engine"] = engine
    data["seconds"] = round(time.time() - t0, 1)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, out)
    stage("완료")


if __name__ == "__main__":
    main()
