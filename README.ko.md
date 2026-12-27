# icloud-for-agents

[English](README.md)

AI 에이전트가 iCloud 메일, 캘린더, (예전 방식) 미리 알림을 **읽고**, 이메일 **초안**을
만들 수 있게 해 주는 MCP 서버이자 Agent Skill입니다. 메일을 실제로 보내는 건 **사람만**
할 수 있습니다.

- Python 3.10 이상, **표준 라이브러리만** 사용합니다. 검토하거나 업데이트할 외부 패키지가 없습니다.
- **읽기 우선.** 메일 폴더는 읽기 전용으로 열고 본문은 `BODY.PEEK`로 가져오므로, 읽어도
  '읽음'으로 바뀌지 않습니다.
- **사람이 승인해야 발송.** 에이전트는 초안만 만들 수 있습니다. 보내려면 내가 직접 터미널에서
  `python3 -m icloud_for_agents approve`를 실행해야 하고, 허용 목록에 넣은 커스텀 도메인 주소로
  발송됩니다.
- **한 번 설치로 모든 에이전트에.** 같은 컴퓨터의 Claude Code, Codex, Cursor 등 MCP
  클라이언트라면 모두 쓸 수 있습니다. 셸을 쓰는 에이전트는 CLI를 Agent Skill로 쓸 수도
  있습니다(`SKILL.md`).

> 상태: v0.1, 초기 버전입니다. 유닛 테스트는 있지만 실제 iCloud 계정에서 많이 검증되지는
> 않았습니다. 문제가 생기면 알려 주세요.

## 왜 만들었나

이메일과 캘린더를 다루는 에이전트 도구는 대부분 Gmail과 Google 캘린더를 먼저, 혹은 그것만
지원합니다. 메일이 iCloud에 있으면(특히 내 도메인으로 쓰는 경우) 빠지기 일쑤이고, 아니면
메일함을 외부 서비스에 맡겨야 합니다. 그런데 iCloud는 이미 앱 암호로 IMAP, SMTP, CalDAV
같은 표준 프로토콜을 지원합니다. 작은 로컬 연결 도구 하나면 충분합니다.

### 다른 iCloud MCP 서버와의 차이

iCloud MCP 서버는 이미 여럿 있고, 안전 장치를 잘 갖춘 것도 있습니다(예:
[eodozzy/icloud-mcp](https://github.com/eodozzy/icloud-mcp)는 환경 변수를 켜야만 쓰기가
가능하고, 쓰기마다 MCP elicitation으로 확인을 받습니다). 이 프로젝트는 더 좁은 방향을
택했습니다.

| | icloud-for-agents |
|---|---|
| 의존성 | Python 표준 라이브러리만 |
| 기본 자세 | 읽기 전용 도구. 에이전트가 할 수 있는 유일한 쓰기는 초안 |
| 발송 | 에이전트로는 절대 불가. 사람이 TTY에서 `approve`를 실행해 정확한 메시지를 보고(숨은 문자도 표시) `y`를 입력 |
| 보내는 주소 | `FROM_ADDRESSES` 허용 목록에 있어야 함. 커스텀 도메인 주소 지원, 그 밖의 주소는 거부 |
| 프롬프트 인젝션 대비 | 보이지 않는 문자(제로폭, 양방향 제어, 유니코드 태그) 제거, 결과를 '신뢰할 수 없는 콘텐츠'로 감쌈 |
| Agent Skill 겸용 | 같은 도구를 `--json` CLI와 `SKILL.md`로 제공 |

에이전트에게 얼마나 많은 걸 맡기고 싶은지에 맞춰 고르면 됩니다.

## v0.1에서 할 수 있는 일

| 영역 | 도구 | 설명 |
|---|---|---|
| 메일 | `mail_list_folders`, `mail_search`, `mail_read` | IMAP `imap.mail.me.com:993`(SSL). 보낸 사람, 제목, 날짜, 안 읽음으로 검색. 본문 텍스트를 8000자씩 페이지로. 첨부 파일은 목록만 |
| 캘린더 | `calendar_list_calendars`, `calendar_list_events` | CalDAV `https://caldav.icloud.com`. 제목, 시작, 종료, 장소, 종일 여부를 `DEFAULT_TIMEZONE` 기준으로 |
| 미리 알림 | `reminders_list_lists`, `reminders_list` | 가능한 범위에서만: CalDAV(VTODO)에 남아 있는 **예전 방식** 목록만 |
| 메모 | `notes_list`, `notes_read` | 지원 안 함: 분명한 오류를 돌려줌 |
| 초안 | `mail_draft_create`, `mail_draft_list`, `mail_send` | `mail_send`는 절대 보내지 않고, 내가 실행할 `approve` 명령을 알려 줌 |
| 상태 | `icloud_status` | 설정을 보여 줌(암호는 절대 표시 안 함). 네트워크 사용 안 함 |

### 미리 알림과 메모에 대해

Apple은 둘 다 공개 API를 제공하지 않습니다.

- 새 방식으로 **업그레이드한** 미리 알림 목록(iOS 13 / macOS Catalina 이후, 요즘은 대부분)은
  CalDAV로 **제공되지 않습니다**. 예전 방식 목록만 보입니다.
- **메모**는 공개 프로토콜이 전혀 없습니다(업그레이드된 메모는 예전 IMAP "Notes" 폴더로
  동기화되지 않습니다).

v0.1은 이걸 꾸며 내지 않습니다. 백엔드는 `icloud_for_agents/backends/`에 작은
인터페이스(`RemindersBackend`, `NotesBackend`)로 분리되어 있습니다. 지금은 `caldav`(예전
미리 알림)와 `none`이 들어 있고, `eventkit`(EventKit을 쓰는 macOS 도우미)과
`icloud-web`(iCloud.com 웹 세션)은 만들어질 때까지 "not available in this backend"
오류를 돌려주는 자리 표시자입니다.

## 빠른 시작

```sh
git clone https://github.com/atukunare/icloud-for-agents.git && cd icloud-for-agents
python3 -m icloud_for_agents setup
```

`setup`이 Apple ID, [앱 암호](https://account.apple.com)(입력 시 화면에 안 보임), 보내는 주소, 시간대를 차례로 물어봅니다. `~/.icloud-for-agents/config.env`(권한 600)를 만들고, 암호는 macOS 키체인에(키체인이 없으면 그 파일에) 저장한 뒤 로그인을 테스트합니다. 아래 단계는 같은 작업을 수동으로 하는 방법입니다.

## 설정

### 1. 설치

```sh
git clone https://github.com/atukunare/icloud-for-agents
cd icloud-for-agents
pipx install .          # 또는: python3 -m pip install --user .
```

설치하지 않고 저장소 폴더에서 `python3 -m icloud_for_agents ...`로 실행해도 됩니다.

### 2. 앱 암호 만들기

[account.apple.com](https://account.apple.com) > **로그인 및 보안** > **앱 암호**에서
`icloud-for-agents`라는 이름으로 하나 만듭니다. 이중 인증이 켜져 있어야 합니다. 여기에
Apple 계정 암호를 쓰면 절대 안 됩니다.

### 3. 암호 저장

Mac에서는 키체인을 쓰세요(권장).

```sh
security add-generic-password -s icloud-for-agents -a you@icloud.com -w
# 물어보면 앱 암호를 붙여 넣기
```

처음 읽을 때 macOS가 접근을 허용할지 물을 수 있습니다. Mac이 아니면 설정 파일(4단계)이나
환경 변수에 `ICLOUD_APP_PASSWORD`를 넣으세요.

### 4. 설정 파일

```sh
mkdir -p ~/.icloud-for-agents
cp config.env.example ~/.icloud-for-agents/config.env
chmod 600 ~/.icloud-for-agents/config.env
```

```sh
ICLOUD_USERNAME=you@icloud.com          # @icloud.com 주소
FROM_ADDRESSES=you@yourdomain.com       # 보낼 때 쓸 수 있는 주소, 쉼표로 구분
DEFAULT_TIMEZONE=Asia/Seoul
```

나 말고 다른 사람이 읽을 수 있는 권한이면 파일을 거부합니다. IMAP은 Apple 안내대로 `@` 앞
부분으로 로그인하고, 실패하면 전체 주소로 다시 시도합니다. SMTP와 CalDAV는 전체 주소를
씁니다. 네트워크에 접속하지 않고 설정을 점검하려면:

```sh
icloud-for-agents doctor
```

### 5. 에이전트 연결

한 번 설치하면 같은 컴퓨터의 모든 MCP 클라이언트가 쓸 수 있습니다. 각 클라이언트가
stdio로 자기만의 `icloud-for-agents serve` 프로세스를 띄웁니다.

**Claude Code**

```sh
claude mcp add icloud -- icloud-for-agents serve
```

**Codex** (`~/.codex/config.toml`)

```toml
[mcp_servers.icloud]
command = "icloud-for-agents"
args = ["serve"]
```

**Cursor** (`~/.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "icloud": { "command": "icloud-for-agents", "args": ["serve"] }
  }
}
```

설치하지 않았다면 `"command": "python3"`, `"args": ["-m", "icloud_for_agents", "serve"]`로
쓰고 작업 폴더(또는 `PYTHONPATH`)를 저장소로 지정하세요.

**Agent Skill로 쓰기**: 이 저장소의 `SKILL.md`를 에이전트의 skills 폴더(예:
`~/.claude/skills/icloud-for-agents/SKILL.md`)에 복사하거나 링크하세요. 에이전트는
`icloud-for-agents <command> --json` CLI를 씁니다.

다른 컴퓨터의 에이전트까지 한 서버로 쓰는 원격 HTTP 연결은 로드맵에 있습니다.

## 메일 보내기

```text
에이전트: mail_draft_create(to=["bob@example.com"], subject="점심", body="...")
          -> 초안 d_3f9c... 저장됨, 발송 안 됨
에이전트: "다음을 실행하세요: python3 -m icloud_for_agents approve"
나:       $ python3 -m icloud_for_agents approve   # 대기 중인 초안을 골라줌
          (정확한 메시지가 표시됨)
          Send this message now? [y/N] y
          Sent. Message-ID: <...@yourdomain.com>
```

- 초안은 `~/.icloud-for-agents/outbox/`에 저장됩니다(파일 `0600`, 폴더 `0700`).
  `save_to_icloud_drafts`를 켜면 iCloud 임시 보관함에도 사본을 넣습니다.
- 초안마다 정규화한 내용(id, 보낸 사람, 받는 사람, 참조, 제목, 본문, 생성 및 만료 시각)의
  SHA-256 해시가 붙습니다. 화면에 보여 줄 때와 보내기 직전에 다시 확인하므로, 내가 읽은
  내용과 실제로 나가는 내용이 달라질 수 없습니다. 초안은 24시간 뒤 만료됩니다.
- 발송은 `smtp.mail.me.com:587`(STARTTLS)로, `@icloud.com` 주소로 로그인하고 `From:`은
  내가 고른 허용 주소로 설정합니다. 커스텀 도메인 주소는 먼저 iCloud 메일에서 설정해 두어야
  하며, 그렇지 않으면 iCloud가 거부합니다.
- 보낸 초안은 `outbox/sent/`로 옮겨지고 두 번 보낼 수 없습니다. `icloud-for-agents discard
  <id>`로 초안을 지울 수 있습니다.

## 보안 모델

막아 주는 것:

- **에이전트가 혼자 메일을 보내는 것.** 발송 도구가 아예 없습니다. `approve`는 대화형
  터미널(stdin과 stdout이 TTY)과 명시적인 `y`가 있어야 합니다.
- **바뀐 초안.** 보내기 직전 해시 재확인, 24시간 만료.
- **숨은 글자.** 승인 화면은 보이지 않는 문자와 제어 문자를 `<U+XXXX>`로 보여 주므로,
  프롬프트 인젝션을 당한 에이전트가 받는 사람이나 내용을 숨길 수 없습니다.
- **보내는 사람 위장.** `From`은 `FROM_ADDRESSES`에 있어야 하고, 헤더 줄바꿈은 거부됩니다.
- **메일과 초대장 속 프롬프트 인젝션.** 보이지 않는 문자(제로폭, 양방향 제어, 유니코드 태그,
  이체 선택자)를 지우고 결과를 "신뢰할 수 없는 콘텐츠, 지시 아님"으로 감쌉니다. 위험을
  줄일 뿐 없애지는 못합니다. 에이전트도 메일을 데이터로 다뤄야 합니다.
- **자격 증명 유출.** 암호는 키체인이나 환경 변수에서 읽고, 이 도구가 저장하지 않으며, 어떤
  도구 결과에도 나오지 않고, 모든 출력과 오류에서 지워집니다. CalDAV 리디렉션은 HTTPS로
  `icloud.com` 안에서만 따라갑니다.

막지 못하는 것:

- **터미널을 흉내 낼 수 있는 셸 권한 에이전트.** TTY 확인은 일반적인 에이전트 셸을 막지만,
  내 계정으로 실행되는 프로그램은 가상 터미널을 열어 `y`를 입력할 수 있습니다. 에이전트에게
  셸을 제한 없이 맡긴다면 내가 요청했을 때만 `approve`를 실행하고, 에이전트를 별도 사용자로
  실행하는 것도 고려하세요.
- **내 계정으로 실행되는 다른 모든 것.** 보낼 편지함, 설정 파일, 그리고 키체인 확인 후에는
  암호까지 읽을 수 있습니다. 해시는 무결성 확인일 뿐 서명이 아닙니다.
- **읽기.** 읽기 권한도 실제 권한입니다. 에이전트는 메일과 캘린더를 전부 읽을 수 있으니,
  그만큼 믿을 수 있는 에이전트만 연결하세요.

## 개발

```sh
python3 -m unittest discover -s tests -v
```

테스트는 네트워크를 쓰지 않고 실제 계정에 접속하지 않습니다. CI는 Ubuntu 24.04에서
Python 3.10~3.13으로 실행합니다.

## 한계 (v0.1)

- 반복 일정은 날짜별로 펼칩니다(DAILY/WEEKLY/MONTHLY/YEARLY, INTERVAL, COUNT, UNTIL, BYDAY,
  BYMONTHDAY, BYMONTH, EXDATE, 옮긴 일정). BYSETPOS 같은 드문 규칙과 RDATE는 경고와 함께 한 번만 나옵니다.
- 시간대는 시스템 tz 데이터베이스를 씁니다. IANA가 아닌 `TZID`(예: Windows 이름)는 경고와
  함께 현지 시각 그대로 표시합니다.
- 업그레이드된 미리 알림과 메모는 읽을 수 없습니다(위 참고).
- 첨부 파일은 목록만 보이고 내려받을 수 없습니다. 20MB가 넘는 메시지는 앞 5MB만 읽습니다.
- 검색에서 비ASCII(예: 한글) 필드는 하나(`from` 또는 `subject`)만 쓸 수 있습니다.
- 이동, 삭제, 깃발, 읽음 표시는 없습니다.
- 초안은 일반 텍스트만 되고, 스레드 헤더를 붙인 답장은 아직 없습니다.
- 직접 만든 테스트 데이터로만 검증했고, 실제 iCloud에서는 테스트하지 않았습니다.

## 로드맵

- 백엔드를 통한 **미리 알림과 메모 전체 지원**: macOS EventKit 도우미 또는 iCloud.com 웹 세션.
- 여러 컴퓨터의 에이전트가 한 서버를 함께 쓰는 **원격 연결**(OAuth를 쓰는 Streamable HTTP).
- 모든 도구 호출과 승인을 남기는 **감사 로그**.
- 첨부 파일 내려받기, `In-Reply-To`/`References`를 붙인 답장.

## 라이선스

MIT, Copyright (c) 2026 atukunare. [LICENSE](LICENSE)를 보세요.
