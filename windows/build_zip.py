"""배포용 zip 만들기: python windows/build_zip.py [출력.zip]

코드담기/ 폴더 하나에 앱, 분석 작업, 실행 파일, 사용법, 코드 엔진(chordengine)을 담습니다.
"""

import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / "engine" / "chordengine"
FILES = ["chord_app.py", "analyze_worker.py", "코드담기 실행.bat", "사용법.md"]
ENGINE_FILES = ["__init__.py", "analyze.py", "btc.py", "BTC_LICENSE"]


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "코드담기.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES:
            z.write(HERE / f, f"코드담기/{f}")
        for f in ENGINE_FILES:
            z.write(ENGINE / f, f"코드담기/chordengine/{f}")
    print(out, out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
