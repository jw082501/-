# 금융·자본시장 일일 리포트 자동 발송 시스템

한국은행(BOK), 자본시장연구원(KCMI), 한국거래소(KRX), 한국예탁결제원(KSD)의 신규 보고서 및 보도자료를 매일 오전 8시(KST)에 수집·요약하여 이메일로 발송하는 GitHub Actions 기반 파이프라인입니다.

## 디렉터리 구조

- `src/report_digest.py`: 4개 기관 수집, PDF 텍스트 추출, Gemini 요약, 중복 제거, HTML 메일 발송
- `.github/workflows/daily_digest.yml`: 매일 KST 08:00(UTC 23:00) 자동 실행 및 발송 이력 커밋
- `state/seen_reports.json`: 이미 발송한 보고서 URL 기록 (중복 발송 방지)
- `requirements.txt`: Python 패키지 목록

## 설정 방법

1. GitHub에 새 저장소(Private 권장)를 만들고 이 폴더의 파일들을 업로드합니다.
2. 저장소의 **Settings > Secrets and variables > Actions > New repository secret**에서 아래 환경변수를 등록합니다.

| Secret 이름 | 설명 | 예시 |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | Google AI Studio에서 발급한 API 키 | `AIza...` |
| `SMTP_HOST` | SMTP 서버 주소 | `smtp.gmail.com` |
| `SMTP_PORT` | SMTP 포트 | `587` |
| `EMAIL_SENDER` | 발신 이메일 주소 | `yourname@gmail.com` |
| `EMAIL_PASSWORD` | Gmail 앱 비밀번호 (16자리) | `abcd efgh ijkl mnop` |
| `EMAIL_RECIPIENT` | 수신 이메일 주소 (쉼표로 복수 지정 가능) | `me@example.com` |

3. Gmail을 발신 서버로 쓸 경우 Google 계정 보안 설정에서 **2단계 인증**을 켠 뒤 **앱 비밀번호**를 발급받아 `EMAIL_PASSWORD`에 입력해야 합니다.
4. **Actions > Daily Financial Report Digest > Run workflow**를 눌러 수동 테스트를 진행합니다.

## 참고 사항

- 각 기관 웹사이트의 HTML 구조나 게시판 경로가 변경되면 `src/report_digest.py`의 CSS 선택자(`soup.select(...)`)를 업데이트해야 합니다.
- 한국예탁결제원(KSD)은 기본값으로 한국금융연구원의 주요기관 보도자료 게시판에서 예탁결제원 항목을 필터링하며, 필요 시 `KSD_BOARD_URL` 환경변수로 공식 게시판 URL을 지정할 수 있습니다.
- 로컬에서 메일 발송 없이 수집 결과만 확인하려면 `DRY_RUN=true python src/report_digest.py`로 실행하세요.
