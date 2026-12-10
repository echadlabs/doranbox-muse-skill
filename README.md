# 도란박스 Muse 스킬

Muse에서 도란박스(구 PocketLens) 가계부를 조회하고, 승인 뒤에만 지출·빚 상환을 기록하는 스킬입니다.

## English description

DoranBox is a privacy-first Korean household ledger app that works from card-statement screenshots, with no bank
linking or SMS access. With this connector, Muse can answer questions such as "how much did I spend this month?",
"when are my card bills due?" and "how much debt do I have left?" from your own account data. The two write tools
only record entries in your ledger and never move money, and each write is shown to you for approval first.
A read-only API key is recommended to start; you can revoke any key in the app at any time.

Short version: Ask Muse about your DoranBox household ledger: this month's spending, card bills and remaining debts.
Expenses and debt-payment records are saved only after you review and approve them.

Technical summary: a Muse skill (`SKILL.md` + `scripts/doranbox.py`, Python 3.8+, stdlib only) that calls the DoranBox
REST API (`/api/external/*`, API-key auth) and writes only after a preview and explicit user approval (`--yes`).
The API key comes from env `DORANBOX_API_KEY` and is never printed. The API itself is described in
[`openapi.yaml`](openapi.yaml) and [`docs/API.md`](docs/API.md).

## 구성

| 파일 | 내용 |
|---|---|
| `SKILL.md` | Muse가 읽는 스킬 설명(트리거, 읽기/쓰기 구분, 승인 절차, 실패 처리) |
| `scripts/doranbox.py` | API 호출 스크립트. 서브커맨드 7개 |
| `scripts/gen_manifest.py` | `manifest.json` 생성·검증 |
| `manifest.json` | 파일별 SHA-256 (자기 자신 제외) |
| `openapi.yaml` | /api/external/* 7개 동작의 OpenAPI 3 명세 |
| `docs/API.md` | API 문서: 도구별 읽기/쓰기, 오류 코드, 속도 제한 |
| `tests/` | unittest (로컬 가짜 서버만 사용) |
| `ACCEPTANCE.md` | Muse에서 직접 해 볼 수용 테스트 5개 |
| `LICENSE` | MIT 라이선스 |
| `SECURITY.md` | 취약점 제보 방법(연락처는 자리표시) |

## 요구사항

- Python 3.8 이상. 표준 라이브러리만 씁니다(설치할 패키지 없음).
- 도란박스 API 키.

## 설치 순서

1. **키 발급** — 도란박스 앱 설정 > API 키에서 키를 만듭니다. 처음에는 **read 권한** 키를 권장합니다.
   지출·상환 기록까지 쓰려면 **write 키를 따로** 발급합니다.
2. **Muse에 스킬 전달** — 이 저장소(https://github.com/echadlabs/doranbox-muse-skill, 제품 소스 없이 이 스킬만 담은
   공개 저장소)의 URL이나 파일을 Muse에 전달합니다.
   > 주의: "Muse가 GitHub 저장소 URL로 스킬을 받는다"는 것은 **비공식 커뮤니티 방식이며 동작을 검증하지 못했습니다.**
   > Meta의 공식 안내에서 확인된 설치 경로가 아닙니다. 되지 않으면 SKILL.md와 scripts/ 파일을 직접 전달하세요.
3. **감사 요청** — Muse에 "설치 전에 감사해 줘"라고 요청해 스크립트가 무엇을 하는지 확인받습니다.
4. **설치** — 감사 결과를 보고 설치를 승인합니다. 키는 Muse의 **보안 자격 증명 프롬프트**에만 입력합니다(이 방식이
   스킬에서 실제로 되는지는 아직 미검증). 채팅창에 키를 붙여넣지 마세요.
5. **연결 확인** — "도란박스 연결 확인해 줘" → 내부적으로 `python3 scripts/doranbox.py verify`가 실행되고
   이름만 표시되면 정상입니다.

## 환경 변수

| 이름 | 필수 | 설명 |
|---|---|---|
| `DORANBOX_API_KEY` | 예 | API 키. 없으면 `POCKET_LENS_API_KEY`를 씁니다. 둘 다 없으면 요청 없이 종료(코드 2) |
| `POCKET_LENS_API_KEY` | – | 예전 이름(호환용). `DORANBOX_API_KEY`가 우선 |
| `DORANBOX_API_URL` | 아니오 | 기본 `https://pocketlens.app`. **허용 목록에는 `https://pocketlens.app` 하나뿐**이며, 그 밖의 주소(다른 호스트, http, localhost, 경로·포트 포함)는 요청 전에 거부합니다. 사용자가 명시적으로 요청하지 않는 한 바꾸지 않습니다 |

## 명령

```bash
python3 scripts/doranbox.py verify
python3 scripts/doranbox.py categories
python3 scripts/doranbox.py summary --month 2026-12
python3 scripts/doranbox.py bills --month 2026-12
python3 scripts/doranbox.py debts
python3 scripts/doranbox.py create-transaction '{"merchant":"김밥천국","amount":7000,"date":"2026-12-10T12:30:00+09:00"}'        # 미리보기
python3 scripts/doranbox.py create-transaction '{"merchant":"김밥천국","amount":7000,"date":"2026-12-10T12:30:00+09:00"}' --yes  # 실제 저장
python3 scripts/doranbox.py record-debt-payment '{"debtId":"<debts에서 받은 id>","amount":300000}'          # 미리보기
```

종료코드: 0 성공(또는 미리보기), 1 서버·네트워크 오류, 2 사용법·입력·설정 오류(요청을 보내지 않음).
쓰기 명령은 `--yes`가 없으면 아무것도 보내지 않고 `"preview": true` JSON만 출력합니다.
자동 재시도·폴링은 없습니다. 401/403/429 등은 한 번 실패하면 바로 종료합니다.

## 무결성 검증

저장소 루트(스킬 폴더)에서:

```bash
python3 scripts/gen_manifest.py --check                       # 모든 파일이 manifest와 같으면 "OK N files"
python3 scripts/gen_manifest.py --sha256sum | shasum -a 256 -c -   # shasum으로 교차 확인 (모두 OK)
```

파일을 고친 뒤에는 `python3 scripts/gen_manifest.py`로 manifest를 다시 만듭니다.

## 테스트

저장소 루트에서:

```bash
python3 -m unittest discover tests -v
```

테스트는 127.0.0.1 임의 포트의 가짜 HTTP 서버만 쓰고, 가짜 키(`pk_test_FAKE_...`)만 씁니다. 실서버에 접속하지 않습니다.
(스크립트 본체는 `https://pocketlens.app`만 허용하므로, 테스트 실행기가 파이썬에서 가짜 서버 주소를 허용 목록에 더합니다.)

## 제거

1. Muse에 "도란박스 스킬 삭제해 줘"라고 요청해 Muse VM의 설치 폴더를 지우게 합니다.
2. 도란박스 설정 > API 키에서 Muse에 줬던 키를 **폐기**합니다. 다시 쓸 때는 새로 발급합니다.

## 보안 주의

- 키는 Muse 보안 자격 증명 프롬프트에만 입력합니다. 채팅·이슈·커밋에 붙이지 않습니다. 노출됐다면 즉시 폐기·재발급합니다.
- 스크립트는 키를 어떤 출력에도 쓰지 않고, 응답의 `email` 필드를 모두 지운 뒤 출력합니다.
- 키는 `https://pocketlens.app`로만 보냅니다(허용 목록). http·다른 호스트·리다이렉트는 거부합니다.
- 실데이터·실제 키로 하는 시험(`ACCEPTANCE.md`)은 운영자만 합니다.
- 취약점 제보는 `SECURITY.md`를 보세요.

## 라이선스

MIT License. Copyright (c) 2026 Echad Labs (에하드랩스 주식회사). 자세한 내용은 [`LICENSE`](LICENSE)를 보세요.
