# icloud-for-agents

[English](README.md)

AI 에이전트가 iCloud 메일, 캘린더, 미리 알림, 메모를 **읽고**, 내 커스텀 도메인 주소로
**답장 초안**을 만들고, 내가 승인한 것만 **보낼** 수 있게 해 주는 MCP 서버이자 Agent
Skill입니다.

- Python 3.10 이상, **표준 라이브러리만** 사용합니다. 검토하거나 업데이트할 외부 패키지가 없습니다.
- **읽기 우선.** 메일 폴더는 읽기 전용으로 열고 본문은 `BODY.PEEK`로 가져오므로, 읽어도
  '읽음'으로 바뀌지 않습니다.
- **승인해야 발송.** 에이전트는 초안을 만듭니다. 기본값에서는 내가 직접 터미널에서
  `python3 -m icloud_for_agents approve`를 실행해야만 발송되고, 허용 목록에 넣은 커스텀
  도메인 주소로 나갑니다. 원하면(`ALLOW_AGENT_SEND=true`) 채팅에서 내가 확인한 초안을
  에이전트가 보내게 할 수 있습니다(해시 고정, 받는 사람 수 제한, 감사 로그).
- **로컬이든 원격이든.** 같은 컴퓨터의 Claude Code, Codex, Cursor 등은 stdio로 씁니다.
  호스팅형 AI 비서는 항상 켜 둔 Mac에서 Cloudflare Tunnel을 거치거나 Linux 서버/Docker에서
  **원격 MCP 서버**(streamable HTTP + Bearer 토큰)로 접속합니다. 셸을 쓰는 에이전트는 CLI를
  Agent Skill로 쓸 수도 있습니다(`SKILL.md`).

> 상태: v0.3, 초기 버전입니다. 유닛 테스트는 있지만 실제 iCloud 계정에서 많이 검증되지는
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
| 발송 | 기본값: 에이전트로는 불가. 사람이 TTY에서 `approve`를 실행해 정확한 메시지를 보고(숨은 문자도 표시) `y`를 입력. 선택: 채팅에서 확인한 해시 고정 초안을 에이전트가 발송 |
| 보내는 주소 | `FROM_ADDRESSES` 허용 목록에 있어야 함. 커스텀 도메인 주소 지원, 그 밖의 주소는 거부 |
| 프롬프트 인젝션 대비 | 보이지 않는 문자(제로폭, 양방향 제어, 유니코드 태그) 제거, 결과를 '신뢰할 수 없는 콘텐츠'로 감쌈 |
| Agent Skill 겸용 | 같은 도구를 `--json` CLI와 `SKILL.md`로 제공 |

에이전트에게 얼마나 많은 걸 맡기고 싶은지에 맞춰 고르면 됩니다.

## v0.3에서 할 수 있는 일

| 영역 | 도구 | 설명 |
|---|---|---|
| 메일 | `mail_list_folders`, `mail_search`, `mail_read` | IMAP `imap.mail.me.com:993`(SSL). 보낸 사람, 제목, 날짜, 안 읽음으로 검색. 본문 텍스트를 8000자씩 페이지로. 첨부 파일은 목록만 |
| 캘린더 | `calendar_list_calendars`, `calendar_list_events` | CalDAV `https://caldav.icloud.com`. 반복 일정을 펼쳐서 `DEFAULT_TIMEZONE` 기준으로 |
| 미리 알림 | `reminders_list_lists`, `reminders_list` | macOS 백엔드(`eventkit`): 모든 목록, 마감일·우선순위·깃발·메모 포함. 그 밖(`caldav`): 예전 방식 목록만 |
| 메모 | `notes_list`, `notes_read` | macOS 백엔드(`applescript`): 폴더별 목록, 일반 텍스트로 읽기. 그 밖: "macOS 백엔드 필요" 오류 |
| 브리핑 | `briefing` | 한 번 호출로 오늘·다가오는 일정, 지났거나 곧 마감인 미리 알림, 받은 편지함의 안 읽은 메일 수와 최신 10개. 항목별로 따로 실패 |
| 초안 | `mail_draft_create`, `mail_reply`, `mail_draft_list` | `mail_reply`는 스레드를 이어 주고(`In-Reply-To`, `References`, `Re:`), 원문을 인용하고, 메일을 받은 주소로 답장 |
| 발송 | `mail_send` | 기본값: 보내지 않고 `approve` 명령을 알려 줌. `ALLOW_AGENT_SEND=true`면 확인한 `sha256`의 초안을 발송 |
| 상태 | `icloud_status` | 설정을 보여 줌(암호는 절대 표시 안 함). 네트워크 사용 안 함 |

### 미리 알림과 메모에 대해

Apple은 둘 다 네트워크 API가 없습니다. 업그레이드된 미리 알림 목록(iOS 13 이후)은
CalDAV에 없고, 메모는 공개 프로토콜이 없습니다. 그래서 v0.3은 iCloud에 로그인된 **Mac의
앱에서** JXA(`osascript -l JavaScript`)로 읽습니다.

- `ICLOUD_REMINDERS_BACKEND=eventkit`(macOS에서는 setup이 설정합니다). **메모는 기본으로 꺼져
  있습니다.** 메모에는 비밀번호·계정 정보가 들어있는 경우가 많아서요. 모든 메모를 에이전트에게
  보여줘도 될 때만 `ICLOUD_NOTES_BACKEND=applescript`로 켜세요. 스크립트는 고정된 상수이고, 인자는 JSON 값 하나로 넘기며 코드에
  끼워 넣지 않습니다. 출력도 신뢰하지 않는 데이터로 다룹니다(보이지 않는 문자 제거).
- **처음 실행할 때** macOS가 "... 이(가) 미리 알림/메모를 제어하려고 합니다"(자동화 권한)를
  묻습니다. **확인**을 누르세요. 터미널에서 `python3 -m icloud_for_agents reminders`와
  `python3 -m icloud_for_agents notes`를 한 번씩 실행해 두세요. 백그라운드 서비스(별도
  프로세스 `python3`)는 비서가 처음 쓸 때 Mac 화면에서 한 번 더 물을 수 있습니다. 거부했다면
  시스템 설정 > 개인정보 보호 및 보안 > 자동화에서 켜면 됩니다.
- Linux(또는 Mac 앱이 없는 환경)에서는 미리 알림은 예전 CalDAV 목록만, 메모는 "macOS 백엔드
  필요" 오류를 돌려줍니다. 꾸며 낸 데이터는 없습니다.

## 빠른 시작

```sh
git clone https://github.com/atukunare/icloud-for-agents.git && cd icloud-for-agents
python3 -m icloud_for_agents setup
```

`setup`이 Apple ID, [앱 암호](https://account.apple.com)(입력 시 화면에 안 보임), 보내는 주소, 시간대를 차례로 물어봅니다. `~/.icloud-for-agents/config.env`(권한 600)를 만들고, 암호는 macOS 키체인에(키체인이 없으면 그 파일에) 저장한 뒤 로그인을 테스트합니다. 이어서 비서가 채팅으로 물어본 뒤 메일을 보내도 되는지(기본: 아니요) 묻고, Mac에서는 호스팅형 비서용 원격 접속을 설정합니다(기본: 예, [호스팅형 비서 연결](#호스팅형-비서-연결-원격-mcp) 참고). 아래 단계는 같은 작업을 수동으로 하는 방법입니다.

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

인터넷에 있는 호스팅형 비서는 다음 절을 보세요.

## 호스팅형 비서 연결 (원격 MCP)

호스팅형 AI 비서는 내 컴퓨터에서 프로세스를 띄울 수 없으므로, 서버를 **streamable HTTP**
(MCP 2025-06-18, `POST /mcp`, JSON 응답)로 실행하고 비서는 `Authorization: Bearer <토큰>`으로
호출합니다. 두 가지 방법이 있습니다.

### 방법 A: 항상 켜 둔 Mac(Mac mini) + Cloudflare Tunnel (권장)

미리 알림과 메모까지 모두 됩니다.

```sh
brew install cloudflared                      # 한 번만 (무료, Cloudflare 계정 불필요)
git clone https://github.com/atukunare/icloud-for-agents.git && cd icloud-for-agents
python3 -m icloud_for_agents setup            # 원격 관련 질문은 모두 Enter
```

그러면 `setup`이 알아서:

1. 32바이트 Bearer 토큰을 만들어 키체인(서비스 `icloud-for-agents-http`)에 저장하고,
2. `~/Library/LaunchAgents/com.atukunare.icloud-for-agents.plist`(`127.0.0.1:8765`에서
   `serve --http`, `KeepAlive`)를 만들어 `launchctl`로 실행하고,
3. `cloudflared`가 설치되어 있으면 `cloudflared tunnel --url http://127.0.0.1:8765`를 실행하는
   두 번째 서비스(`com.atukunare.icloud-for-agents.tunnel`)를 띄워 로그에서
   `https://<임의>.trycloudflare.com` 주소를 읽고,
4. 비서에게 줄 두 값, **Server URL**(`https://<임의>.trycloudflare.com/mcp`)과 **Token**을
   상자에 담아 보여 줍니다. 토큰은 이때 한 번만 표시됩니다.

비서에서 원격 MCP 서버를 추가하고, 전송 방식 **streamable HTTP**, 위 URL, 헤더
`Authorization: Bearer <토큰>`을 넣으면 됩니다.

자주 쓰는 명령:

```sh
python3 -m icloud_for_agents url                  # 현재 터널 주소 (+ /mcp)
python3 -m icloud_for_agents token                # 새 토큰 발급(이전 토큰은 무효), 서비스 재시작
python3 -m icloud_for_agents install-service [--tunnel] [--port 8765]
python3 -m icloud_for_agents uninstall-service    # 두 서비스 중지·삭제
tail -f ~/.icloud-for-agents/logs/server.log ~/.icloud-for-agents/logs/tunnel.log
```

알아 둘 점:

- **퀵 터널 주소는 cloudflared가 다시 시작될 때마다 바뀝니다**(재부팅, 네트워크 변경).
  `url`로 확인해 비서에 다시 넣으세요. 내 도메인의 고정 주소가 필요하면 이름 있는 터널을
  쓰세요.

  ```sh
  cloudflared tunnel login
  cloudflared tunnel create icloud-mcp
  cloudflared tunnel route dns icloud-mcp mcp.yourdomain.com
  cat > ~/.cloudflared/config.yml <<EOF
  tunnel: icloud-mcp
  credentials-file: $HOME/.cloudflared/<tunnel-id>.json
  ingress:
    - hostname: mcp.yourdomain.com
      service: http://127.0.0.1:8765
    - service: http_status:404
  EOF
  sudo cloudflared service install
  ```

  그러면 주소는 `https://mcp.yourdomain.com/mcp`이고 `--tunnel`은 필요 없습니다.
- Mac은 **깨어 있고 로그인된 상태**여야 합니다(launchd 사용자 에이전트, 키체인, 미리 알림·메모
  앱이 로그인 세션을 씁니다). 시스템 설정 > 에너지 > 자동으로 잠자기 방지, 사용자 및 그룹 >
  자동 로그인(FileVault가 켜져 있으면 안 되므로 재부팅 후 한 번 로그인하세요).

### 방법 B: Linux 서버 / VPS (Docker 또는 systemd)

메일, 캘린더, 답장, 초안, 발송은 됩니다. 미리 알림과 메모는 Mac이 필요해서 "macOS 백엔드
필요" 오류를 돌려줍니다(예전 CalDAV 미리 알림 목록은 보입니다).

**Docker Compose**

```sh
git clone https://github.com/atukunare/icloud-for-agents.git && cd icloud-for-agents
cp .env.example .env && chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # MCP_HTTP_TOKEN에 넣기
$EDITOR .env                                  # ICLOUD_USERNAME, ICLOUD_APP_PASSWORD, FROM_ADDRESSES 등
docker compose up -d                          # 127.0.0.1:8765에서 서버 실행
docker compose --profile tunnel up -d         # 선택: Cloudflare Tunnel 추가 (TUNNEL_TOKEN)
```

이미지는 `python:3.12-slim` 기반이고 root가 아닌 사용자로 실행되며, 보낼 편지함과
`audit.jsonl`은 `/data` 볼륨에 두고, 암호와 토큰을 포함한 모든 설정을 환경 변수에서 읽습니다.
터널을 쓰려면 Cloudflare Zero Trust에서 터널을 만들어 토큰을 `TUNNEL_TOKEN`에 넣고, 공개
호스트 이름을 `http://icloud-mcp:8765`로 연결하세요. 초안을 직접 보내려면
`docker compose exec icloud-mcp python -m icloud_for_agents approve`.

**systemd**(Docker 없이): [`deploy/systemd/icloud-for-agents.service`](deploy/systemd/icloud-for-agents.service)의
주석 단계를 따르세요. 권한 없는 사용자로 `EnvironmentFile`을 읽고 127.0.0.1에서만 받습니다.

**바인딩.** `serve --http`는 기본적으로 `127.0.0.1`에만 바인딩합니다. 다른 주소(컨테이너의
`0.0.0.0` 등)는 `--allow-remote-bind`(또는 `MCP_ALLOW_REMOTE_BIND=1`)가 있어야 하고, 이때
경고를 출력합니다. 평문 HTTP이므로 반드시 앞에 HTTPS(Cloudflare Tunnel, Caddy, nginx)를 두고,
포트를 인터넷에 직접 열지 마세요.

### HTTP 엔드포인트

| 요청 | 응답 |
|---|---|
| JSON-RPC 요청을 담은 `POST /mcp` | `200`, `application/json`, JSON-RPC 응답 하나 |
| 알림 또는 응답을 담은 `POST /mcp` | `202`, 빈 본문 |
| `initialize` | `Mcp-Session-Id` 헤더 발급(이후 보내도 되고, 모르는 ID도 받아 줌. 세션 상태 없음) |
| `GET /mcp`, `DELETE /mcp` | `405` (SSE 스트림 없음) |
| Bearer 토큰이 없거나 틀림 | `401`, `WWW-Authenticate: Bearer` |
| `MCP_HTTP_ALLOWED_ORIGINS`에 없는 `Origin` | `403` |
| 1MB 넘는 본문 | `413` |
| `GET /healthz` | `200 ok`, 인증 없음 |

도구 호출은 한 번에 하나씩 처리합니다. 로그(stderr 또는 `logs/server.log`)에는 메서드, 경로,
상태 코드, 클라이언트 IP만 남고 본문과 헤더는 남지 않습니다.

## 메일 보내기

### 기본: 터미널에서 내가 승인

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

### 답장

`mail_reply(uid=..., body="...", reply_all=false)`가 답장을 만들어 줍니다. 받는 사람은 원문의
`Reply-To`(없으면 `From`), 전체 답장이면 나머지 수신자를 참조로 넣되 내 주소는 뺍니다. 제목에는
`Re:`를 한 번만 붙이고, `In-Reply-To`와 `References`로 스레드를 잇고, 원문 앞 2000자를 내
글 아래 인용합니다. 보내는 주소는 원문이 도착한 `FROM_ADDRESSES` 주소이므로, 커스텀 도메인으로
온 메일에는 커스텀 도메인으로 답합니다. `In-Reply-To`와 `References`도 초안 해시에 포함됩니다.

### 선택: 채팅에서 확인하면 비서가 발송

`ALLOW_AGENT_SEND=true`로 설정합니다(setup이 "Let your assistant send mail after it asks you
in chat?"으로 묻습니다). 그러면 `mail_send(draft_id, sha256)`가 다음 조건에서만 보냅니다.

- `sha256`이 저장된 초안과 같고(내가 본 그 버전만 나감), 만료되지 않았고, 아직 안 보냈을 것
- From이 `FROM_ADDRESSES`에 있을 것
- 받는 사람이 `MAX_RECIPIENTS`명(기본 5) 이하이고, `SEND_ALLOWLIST`
  (`friend@example.com,@yourdomain.com`)가 있으면 모두 거기에 맞을 것
- 최근 1시간 동안 에이전트 발송이 `MAX_SENDS_PER_HOUR`(기본 10)회 미만일 것

모든 시도(발송, 거부, 실패)는 `~/.icloud-for-agents/audit.jsonl`에 시각, 초안 ID, 보낸 사람,
받는 사람, 제목, Message-ID로 남습니다(본문은 남기지 않음). 도구 설명과 서버 안내문은 비서에게
`mail_send` 전에 정확한 초안을 보여 주고 내 명시적인 동의를 받으라고 지시합니다.

## 보안 모델

막아 주는 것:

- **에이전트가 혼자 메일을 보내는 것**(기본값). `ALLOW_AGENT_SEND=false`이면 `mail_send`는
  보내지 않습니다. `approve`는 대화형 터미널(stdin과 stdout이 TTY)과 명시적인 `y`가 있어야
  합니다.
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

- **인터넷의 낯선 사람**(원격 모드). 모든 `/mcp` 요청에 Bearer 토큰(무작위 32바이트,
  상수 시간 비교)이 필요합니다. 서버는 localhost에만 바인딩하고 터널이나 HTTPS 프록시만 닿을
  수 있습니다. 브라우저 `Origin`은 목록에 없으면 거부합니다.

막지 못하는 것:

- **에이전트 발송을 켰을 때 프롬프트 인젝션을 당한 에이전트.** `ALLOW_AGENT_SEND=true`이면
  비서를 속이는 메일, 초대장, 메모 때문에 비서가 `mail_send`를 호출할 수 있습니다. 해시 고정,
  받는 사람 수 제한, 허용 목록, 시간당 제한, 감사 로그가 피해를 줄이지만, **남는 사람의 확인은
  비서가 채팅에서 받는 확인뿐**입니다. 그걸 믿을 수 없다면 끄고, 가능하면 `SEND_ALLOWLIST`를
  설정하세요.
- **토큰을 가진 사람.** 토큰은 메일, 캘린더, 미리 알림, 메모 전체 읽기 권한(켰다면 발송까지)입니다.
  비밀로 두고 `token`으로 교체하세요.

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

## 한계 (v0.3)

- 반복 일정은 날짜별로 펼칩니다(DAILY/WEEKLY/MONTHLY/YEARLY, INTERVAL, COUNT, UNTIL, BYDAY,
  BYMONTHDAY, BYMONTH, EXDATE, 옮긴 일정). BYSETPOS 같은 드문 규칙과 RDATE는 경고와 함께 한 번만 나옵니다.
- 시간대는 시스템 tz 데이터베이스를 씁니다. IANA가 아닌 `TZID`(예: Windows 이름)는 경고와
  함께 현지 시각 그대로 표시합니다.
- 미리 알림과 메모는 Mac 백엔드가 필요하고(위 참고), 처음에는 macOS 자동화 권한이 필요합니다.
  암호로 잠근 메모는 읽을 수 없습니다.
- 퀵 터널 주소는 재시작하면 바뀝니다(고정 주소는 이름 있는 터널). 원격 인증은 OAuth가 아닌
  고정 Bearer 토큰입니다.
- 첨부 파일은 목록만 보이고 내려받을 수 없습니다. 20MB가 넘는 메시지는 앞 5MB만 읽습니다.
- 검색에서 비ASCII(예: 한글) 필드는 하나(`from` 또는 `subject`)만 쓸 수 있습니다.
- 이동, 삭제, 깃발, 읽음 표시는 없습니다.
- 초안은 일반 텍스트만 됩니다.
- 미리 알림·메모 스크립트, launchd, 터널은 모의 객체로만 테스트했습니다(CI는 Linux). 메일과
  캘린더 해석은 직접 만든 테스트 데이터로 검증했습니다.

## 로드맵

- Mac 없이 리눅스 서버에서 미리 알림·메모 읽기: iCloud 웹(CloudKit) 백엔드(예: pyicloud)를 선택 설치로. Apple ID 암호와 2단계 인증이 필요하고 1~2달마다 재인증, 비공식 방식.
- 원격 연결용 OAuth.
- 미리 알림과 일정 만들기(확인 후).
- 첨부 파일 내려받기.

## 라이선스

MIT, Copyright (c) 2026 atukunare. [LICENSE](LICENSE)를 보세요.
