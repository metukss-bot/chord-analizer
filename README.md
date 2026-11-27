# 코드 분석 앱

노래 파일을 넣으면 재생하면서 코드 진행을 보여주는 안드로이드 앱 (개인/밴드용).

## 구성
- `engine/` — 코드 인식 엔진 (Python). 음원 → 시간별 코드, 키, BPM.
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
```

## 엔진 동작 방식
화성/타악 분리 → 박자 추적 → CQT 크로마 + 베이스 크로마 → 반 박자 단위로 코드 템플릿
(12근음 × 메이저, 마이너, 7, maj7, m7) 점수 계산 → Viterbi 평활화 → 구간 병합, 키 추정.
