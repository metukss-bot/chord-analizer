# 코드 분석 앱

노래 파일을 넣으면 재생하면서 코드 진행을 보여주는 안드로이드 앱 (개인/밴드용).

## 구성
- `engine/` — 코드 인식 엔진 (Python). 음원 → 시간별 코드, 키, BPM.
- `windows/` — 윈도우용 앱 **코드담기** (유튜브 MP3/MP4 받기 + 코드 분석 + 재생하며 코드 보기).
  사용법은 `windows/사용법.md`, 배포 zip 은 `python windows/build_zip.py 코드담기.zip`.
- `web/` — 아이폰(사파리)용 **코드담기 웹**. 집 윈도우 PC 에서 `server.py` 를 켜 두면 아이폰이 같은 와이파이
  (또는 Tailscale)로 접속해 받기·코드 분석·재생을 합니다. 사용법은 `web/사용법.md`,
  배포 zip 은 `python web/build_zip.py 코드담기-아이폰웹.zip`.
- `server/` — (2단계) 분석 서버
- `app/` — (3단계) 안드로이드 앱

## 엔진 사용법
```bash
cd engine
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m chordengine.analyze 노래.mp3 > result.json   # 코드 목록은 화면에, JSON은 파일로
python -m tests.evaluate                               # 합성 음원 정확도 테스트
python -m tests.real_song 야경.mp3 tests/data/yagyeong.json -v   # 실제 곡과 악보 비교 (음원은 저장소에 없음)
python -m tests.real_songs 음원폴더/                    # tests/data 의 모든 곡 채점 (음원폴더/<이름>.mp3)
python -m tests.fit_chart tests/data/새곡.json 새곡.mp3 --write   # 새 악보의 시작 시간·템포 맞추기
python -m chordengine.analyze 노래.mp3 --classic        # BTC 없이 예전 방식으로 분석
```

## 엔진 동작 방식
기본(BTC): 화성/타악 분리 → 박자 추적 → BTC 트랜스포머 모델(Park et al., ISMIR 2019, MIT 라이선스)이
0.09초마다 코드 확률 계산 (170종 모델 + 메이저/마이너 모델을 섞어 씀) → 반 박자 단위로 평균 → Viterbi 평활화
→ 베이스 크로마로 전위 코드(C/E, D/F#) 표시 → 구간 병합, 키 추정.
모델 파일(약 12MB 2개)은 처음 실행할 때 ~/.cache/chordengine 에 받아 둡니다. torch 가 없으면 예전 방식으로 동작합니다.

예전 방식(--classic): CQT 크로마 + 베이스 크로마 → 반 박자 단위로 코드 템플릿
(12근음 × 메이저, 마이너, 7, maj7, m7, sus4, 슬래시) 점수 계산 → Viterbi 평활화 → 구간 병합, 키 추정.

## 실제 곡 채점 (tests/data, 18곡 + 야경)
소유자 악보 PDF 에서 곡마다 앞부분 8~37마디를 옮겨 적고, 유튜브 음원에 맞춰 시작 시간과 템포를 찾았습니다
(fit_chart: 코드 엔진이 아니라 악보 코드의 음 구성과 음원 크로마가 가장 잘 맞는 위치). 0.05초 단위 시간 가중 채점.
18곡 평균: 예전 방식 근음 63.2% / 완전 일치 28.7% → BTC 결합 근음 84.4% / 완전 일치 53.8%.

## 윈도우 앱 (windows/)
`코드담기 실행.bat` 이 `%LOCALAPPDATA%\ChordDamgi\venv` 에 필요한 패키지를 설치하고 `chord_app.py`(Tkinter)를 띄웁니다.
- 받기: 튜브담기(yt-dlp) 그대로. 받은 곡과 `내 파일 넣기` 로 넣은 곡은 `analyze_worker.py` 를 따로 프로세스로 돌려
  분석하고 결과를 `ChordDamgi\chords\<id>.json` 에 저장합니다 (torch 가 없거나 모델을 못 받으면 예전 방식).
- 재생: ffmpeg 로 44.1kHz 로 풀어 sounddevice 로 내보내고, 내보낸 샘플 수(출력 지연 보정)로 현재 위치를 계산해
  지금/다음 코드, 흐르는 코드 막대, 코드표를 맞춥니다. 조옮김은 곡마다 저장.
