"""배포용 zip 만들기: python web/build_zip.py [출력.zip]

코드담기웹/ 폴더 하나에 서버, 화면(static), 분석 작업, 실행 파일, 사용법, 코드 엔진(chordengine)을 담습니다.
"""

import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ENGINE = ROOT / "engine" / "chordengine"
FILES = ["server.py", "코드담기 웹 서버 실행.bat", "사용법.md"]
ENGINE_FILES = ["__init__.py", "analyze.py", "btc.py", "BTC_LICENSE"]


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "코드담기-아이폰웹.zip")
    top = "코드담기웹"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES:
            z.write(HERE / f, f"{top}/{f}")
        z.write(ROOT / "windows" / "analyze_worker.py", f"{top}/analyze_worker.py")
        for p in sorted((HERE / "static").iterdir()):
            z.write(p, f"{top}/static/{p.name}")
        for f in ENGINE_FILES:
            z.write(ENGINE / f, f"{top}/chordengine/{f}")
    print(out, out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
