# Open Pickle for Mac

Swift 로 만든 맥 앱입니다. 폰 앱과 같은 채팅 하나를 맥에서 이어 봅니다. 모델 키는 없고, 사용자의 개인 런타임(FastAPI)에
Bearer 토큰으로 붙습니다. macOS 15 이상에서 돌고, 바깥 패키지는 쓰지 않습니다.

## 할 수 있는 것

- 지난 대화 이어 보기, 실시간으로 답 받기, 멈추기, 답하는 중에 또 보내기, 답장
- 파일과 사진과 영상 붙이기(끌어다 놓기, 그림 붙여넣기), 답에 붙은 파일 보고 저장하기
- 승인 카드. 카드의 단추를 직접 눌러야 하고, Return 이나 단축키로는 승인도 거절도 되지 않습니다.
- ⌘F 지난 글 찾기
- 답, 승인 요청, 예약 결과 알림. 창을 닫아도 앱은 메뉴 막대에 남아 알립니다.
- ⌃⌥P 로 다른 앱 위에 작은 창 띄우기. 설정에서 바꾸거나 끕니다.
- ⌘3 관리 창. 스케줄, 맡긴 일, 기억, 규칙, 볼트를 보고 고칩니다.

브라우저 넘겨받기와 로그인이나 결제 카드 적기는 아직 폰에서만 됩니다. 맥에서는 "폰에서 이어 해 주세요"로 보입니다.

## 만들기

Xcode 26 이상이 있는 맥에서 돌립니다.

```bash
cd mac
./build-app.sh          # dist/Open Pickle.app
swift test
```

열쇠고리에 Developer ID 인증서가 있으면 그것으로, 없으면 임시로 서명합니다. 서명이 바뀌면 macOS 가 저장한 토큰을 써도 되는지
다시 묻습니다. 공증은 하지 않으므로 다른 맥으로 옮기면 처음 열 때 막힐 수 있습니다.

`OPEN_PICKLE_PICTURES=/tmp/pictures swift test` 로 돌리면 시험이 그린 화면을 PNG 로 남깁니다. CI 도 실행마다 같은 그림을 올립니다.

저장해 둔 연결을 건드리지 않고 개발용 서버에 붙일 때는 이렇게 켭니다.

```bash
open -n --env OPEN_PICKLE_URL=http://127.0.0.1:8000 --env OPEN_PICKLE_API_TOKEN=... --env OPEN_PICKLE_DATA=/tmp/op-mac "dist/Open Pickle.app"
```

## 연결 설정과 이 맥에 두는 것

- 주소는 `https://` 여야 합니다. `http://` 는 Tailscale(`*.ts.net`)과 이 맥에서만 됩니다.
- 토큰은 열쇠고리에만 둡니다.
- 볼트에 적는 값은 `https://` 서버나 이 맥 안의 서버로만 보내고, 이 맥에는 남기지 않습니다.
- 마지막 대화 50개를 `~/Library/Application Support/com.openpickle.mac/` 에 두어 켜자마자 보입니다. 본인만 읽을 수 있습니다.
- 받은 파일은 `~/Library/Caches/com.openpickle.mac/` 에 두고, 하루 지난 것은 앱을 켤 때 지웁니다.
- 설정에서 연결을 지우면 토큰, 대화, 받은 파일을 함께 지웁니다.

## 구성

```text
Sources/OpenPickleKit/    화면이 없는 부분. 통신, 채팅의 상태, 글 해석. 폰 앱의 규칙을 그대로 옮겼다
├── ChatModel.swift       하나뿐인 채팅의 상태
├── Timeline.swift        글의 순서와 서버 기록과의 병합
├── RuntimeAPI.swift      REST 와 /ws/chat
├── Lists.swift           관리 창의 목록을 읽고 바꾸는 규칙
└── Reply.swift           답의 마크다운
Sources/OpenPickle/       화면. 창의 틀과 설정은 SwiftUI, 대화 목록과 본문과 입력 칸은 AppKit
├── Desk.swift            창들과, 알림을 눌렀을 때 갈 곳
├── MessageList.swift     말풍선과 승인 카드의 목록
├── ManageView.swift      관리 창
└── ApprovalCard.swift    승인 카드
Tests/                    시험. FakeServer 는 시험마다 두는 가짜 서버
```

폰 앱과 규칙이 같아야 하는 시험에는 어느 Kotlin 시험과 같은 경우들인지 적혀 있습니다. 한쪽을 고치면 다른 쪽도 고치세요.
