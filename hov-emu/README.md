# 끝내기를 누르고 바로 닫기, 돌리기, 서버 바꾸기

8번의 `single-emu` 와 파일을 나눠 쓰지 않는다. 앱은 고치지 않고, 서버 자리에 넘겨받기만 하는 가짜 서버(`server.py`)를 둔다.

1. 이 폴더를 저장소 맨 위에 `hov-emu/` 로 둔다.
2. 빌드한 `app.apk` 와 `single-emu/tls.sh` 가 만든 `tls.pem`, `tls.key` 를 이 폴더에 복사한다.
3. 가짜 서버가 쓰는 것을 깐다: `/tmp/v/bin/pip install uvicorn starlette websockets`
4. 에뮬레이터 안에서 `PY=/tmp/v/bin/python bash hov-emu/run.sh` 를 돌린다. 흐름 이름을 주면 그것만 돈다.

흐름: `done_close` `cancel_close` `done_rotate` `change_server`. 결과는 `hov-emu/out/`(results.json, 마지막 TOTAL 줄, 실패 화면).
이름에 "(전제)"가 붙은 줄이 실패하면 상황을 만들지 못한 것이라 그 흐름의 결과를 믿지 않는다.

`check/` 는 폰 없이 `drive.py` 를 시험하는 흉내다. 앱이 맞는지는 알려 주지 않는다.
