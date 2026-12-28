"""고침을 하나씩 빼고 시험이 잡는지 본다. python mutate.py <server|android> <번호>"""
import glob, os, subprocess, sys, xml.etree.ElementTree as E

F, M, A, T, G, W, C, P = "app/files.py", "app/main.py", "app/agent.py", "app/tools/files.py", "app/tools/google_mail.py", "app/file_worker.py", "app/answer_check.py", "app/postgres_store.py"
SERVER = [
    ("장면의 위치 정보를 지우지 않음", W, "        scenes.append(read_image(data[4:end], SCENE_MAX_SIDE))\n", "        import base64\n        scenes.append(read_image(data[4:end], SCENE_MAX_SIDE) | {\"images\": [base64.b64encode(data[4:end]).decode()]})\n"),
    ("장면을 줄이지 않음", W, "read_image(data[4:end], SCENE_MAX_SIDE)", "read_image(data[4:end], 2048)"),
    ("소리를 못 듣는다고 알리지 않음", M, "        if unseen_scenes.get():\n            now += f\"\\n{SCENES_ONLY}\"\n", ""),
    ("이어서 온 말의 영상에 알리지 않음", M, "scenes = SCENES_ONLY if any(file.scenes_ms for file in attached) else \"\"", "scenes = \"\""),
    ("못 본 장면을 답 확인에 넘기지 않음", A, "            partly_seen=any(unseen_scenes.get({}).values()),\n", ""),
    ("고칠 것이 없다고 하면 안내를 붙이지 않음", A, "Doubts(links=review.links, watched=review.watched)", "Doubts(links=review.links)"),
    ("다 봤다는 말에 안내를 붙이지 않음", C, "        if self.watched:\n            answer = f\"{answer.rstrip()}\\n\\n{PARTLY_SEEN}\"\n", ""),
    ("더 본 장면을 본 것으로 세지 않음", T, "        unseen.difference_update(scenes)\n", ""),
    ("앞의 8장만 보임", F, "    first = _spread(len(file.scenes_ms), MAX_NEW_IMAGES)\n", "    first = list(range(min(len(file.scenes_ms), MAX_NEW_IMAGES)))\n"),
    ("처음에 앞에서부터 보임", F, "        look[file.id] = _spread(len(file.scenes_ms), -(-left // (len(videos) - number)))\n", "        look[file.id] = list(range(min(len(file.scenes_ms), -(-left // (len(videos) - number)))))\n"),
    ("사진이 많으면 영상 자리를 남기지 않음", F, "    kept = len(videos) * (2 if 2 * len(videos) + len(others) <= left else 1)\n", "    kept = 0\n"),
    ("붙인 영상의 못 본 장면을 적지 않음", M, "        _note_unseen(files)\n        request = earlier.request", "        request = earlier.request"),
    ("이어서 온 영상의 못 본 장면을 적지 않음", M, "            _note_unseen(new_files)\n", ""),
    ("앞선 영상의 못 본 장면을 적지 않음", M, "                    if file.scenes_ms:\n                        unseen_scenes.get()[file.id] = set(range(len(file.scenes_ms)))\n", "                    pass\n"),
    ("원본이 없다고 하지 않음", M, "        if file.scenes_ms:\n            raise HTTPException(\n                status_code=404, detail=\"영상의 원본은", "        if False:\n            raise HTTPException(\n                status_code=404, detail=\"영상의 원본은"),
    ("장면의 시각을 모델에 알리지 않음", F, "            lines.append(_scenes_note(file, look[file.id], shown))\n", "            pass\n"),
    ("토큰 없이도 장면을 받음", M, "    async def upload_scenes(request: Request, rt: RuntimeDep, _: AuthDep = None)", "    async def upload_scenes(request: Request, rt: RuntimeDep)"),
    ("메일에 붙일 수 없다고 하지 않음", G, "            if file.scenes_ms:\n", "            if False:\n"),
    ("시각의 순서를 보지 않음", F, "    if scenes_ms != sorted(set(scenes_ms)) or scenes_ms[0] < 0 or scenes_ms[-1] > duration_ms:\n", "    if False:\n"),
    ("길이를 보지 않음", F, "    if not 0 < duration_ms <= MAX_VIDEO_MS:\n", "    if False:\n"),
    ("사진인지 보지 않음", F, "    if any((_kind_of(scene) or (\"\",))[0] != \"image\" for scene in scenes):\n", "    if False:\n"),
    ("시각과 장면의 수를 견주지 않음", F, " or len(scenes) != len(scenes_ms):", ":"),
    ("예전 DB 에 칸을 더하지 않음", P, "ALTER TABLE files ADD COLUMN IF NOT EXISTS scenes_ms INTEGER[] NOT NULL DEFAULT '{}';\n", ""),
    ("다 못 봤다는 말도 다 봤다는 말로 봄", C, "_NOT_PARTLY = r\"(?:(?!못|않|아니|만\\s|\\d)[^\\n])\"", "_NOT_PARTLY = r\"[^\\n]\""),
    ("쪽이 끝나도 더 있다고 함", T, "        if page < pages:\n            lines.append(f\"(보지 않은 장면이", "        if True:\n            lines.append(f\"(보지 않은 장면이"),
]
D, U = "app/src/main/java/com/openpickle/app/data/", "app/src/main/java/com/openpickle/app/ui/"
AF, AT, CH, SC, FI = D + "AttachmentFiles.kt", U + "Attachments.kt", U + "ChatScreen.kt", U + "ScenesScreen.kt", U + "FindScreen.kt"
ANDROID = [
    ("원본을 그대로 올림", AF, "        if (picked.video) return@withContext uploadVideo(uri, picked.name, tell)\n", ""),
    ("오래 읽을 권한을 받지 않음", AF, "            context.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)\n", ""),
    ("원본이 있는지 보지 않음", AF, "            context.contentResolver.openAssetFileDescriptor(uri, \"r\")?.close() ?: return@withContext null\n", ""),
    ("원본의 자리를 적지 않음", AF, "        originals.edit().putString(file.id, uri.toString()).apply()\n", ""),
    ("영상 앱에 읽을 권한을 주지 않음", AF, "            .setDataAndType(uri, context.contentResolver.getType(uri) ?: file.mime)\n            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)\n", "            .setDataAndType(uri, context.contentResolver.getType(uri) ?: file.mime)\n"),
    ("장면이 없어도 보냄", AF, "            if (scenes.isEmpty()) throw IOException()\n", ""),
    ("열 앱이 없으면 아무 일도 없음", AT, "                files.original(file)?.let(context::startActivity) ?: onMissing(file)\n            } catch (_: ActivityNotFoundException) {\n                onMissing(file)\n", "                files.original(file)?.let(context::startActivity) ?: onMissing(file)\n            } catch (_: ActivityNotFoundException) {\n"),
    ("원본이 없으면 아무 일도 없음", AT, "                files.original(file)?.let(context::startActivity) ?: onMissing(file)\n", "                files.original(file)?.let(context::startActivity)\n"),
    ("붙인 영상에도 저장과 보내기를 둠", AT, "            if (!file.isScenes) {\n                if (isVideo", "            if (file.id != \"\") {\n                if (isVideo"),
    ("붙인 영상에 길이 대신 크기를 적음", AT, "    if (file.isScenes) return \"영상 · ${clockText(file.durationMs ?: 0)}\"\n", ""),
    ("사진만 고르게 함", CH, "ActivityResultContracts.PickVisualMedia.ImageAndVideo", "ActivityResultContracts.PickVisualMedia.ImageOnly"),
    ("사진 고르기의 번호를 이름으로 보임", AF, "it.isBlank() || numbered", "it.isBlank()"),
    ("늘 첫 장면만 보임", SC, ") { Scene(file, files, it) }", ") { Scene(file, files, it * 0) }"),
    ("장면의 시각이 바뀌지 않음", SC, "${clockText(file.scenesMs[pager.currentPage])} · 장면", "${clockText(file.scenesMs[0])} · 장면"),
    ("촘촘히 뽑음", AF, "    val count = (durationMs / SCENE_GAP_MILLIS).coerceIn(1, MAX_SCENES)\n", "    val count = MAX_SCENES\n"),
    ("채팅에서 장면 대신 사진 보기를 엶", CH, "        if (file.isScenes) ScenesScreen(file, files) { viewing = null } else PictureScreen(file, files) { viewing = null }\n", "        PictureScreen(file, files) { viewing = null }\n"),
    ("모아 보기에서 붙인 영상의 장면을 받지 않음", FI, "wanted = !video || shared.file.isScenes", "wanted = !video"),
    ("원본을 가진 앱의 오류에 멈춤", AF, "        } catch (_: RuntimeException) {\n            // 읽을 권한이 없거나", "        } catch (_: SecurityException) {\n            // 읽을 권한이 없거나"),
    ("지워도 원본의 자리를 남김", AF, "    videoOriginals().edit().clear().apply()\n", ""),
    ("지워도 읽을 권한을 남김", AF, "            contentResolver.releasePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)\n", "            uri.toString()\n"),
    ("설정에서 지우면 원본의 자리를 남김", D + "ChatRecords.kt", "context.forgetFiles()", "context.receivedFiles().deleteRecursively()"),
    ("빼도 그만두지 않음", CH, "        uploads.remove(draft.key)?.cancel()\n", ""),
    ("장면마다 멈췄는지 보지 않음", AF, "                currentCoroutineContext().ensureActive()\n", ""),
    ("멈춤을 읽지 못한 것으로 바꿈", AF, "        } catch (stopped: CancellationException) {\n            throw stopped\n", ""),
    ("몇 번째인지 보이지 않음", CH, "scope.launch { update { it.copy(progress = said) } }", "said"),
    ("그만둬도 연결을 끊지 않음", D + "RuntimeApiClient.kt", "        cont.invokeOnCancellation { call.cancel() }\n", ""),
]
where, n = sys.argv[1], sys.argv[2]
L = SERVER if where == "server" else ANDROID
if n == "check":
    bad = [(name, open(path).read().count(a)) for name, path, a, b in L if open(path).read().count(a) != 1]
    print(len(L), "bad", bad); sys.exit(bool(bad))
if n == "count":
    print(len(L)); sys.exit()
name, path, a, b = L[int(n)]
s = open(path).read()
open(path, "w").write(s.replace(a, b))
log = open("mutant.log", "w")
if where == "server":
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-n", "4", "-p", "no:cacheprovider", "--tb=line", "tests/test_video_scenes.py", "tests/test_google_mail.py", "tests/test_answer_check.py"], stdout=log, stderr=log)
    said = open("mutant.log").read()
    failed = [l[7:110] for l in said.splitlines() if l.startswith("FAILED")]
    broken = [l for l in said.splitlines() if l.startswith("ERROR") or "SyntaxError" in l][:3]
else:
    subprocess.run(["bash", "./gradlew", "--no-daemon", ":app:testDebugUnitTest", "--tests", "*SentVideoTest", "--tests", "*VideoCardTest", "--tests", "*MessageFilesTest", "--tests", "*AttachmentFilesTest", "--tests", "*ChatScreenTest"], stdout=log, stderr=log)
    failed = [c.get("name") for p in glob.glob("app/build/test-results/testDebugUnitTest/*.xml") for c in E.parse(p).getroot().iter("testcase") if c.find("failure") is not None]
    broken = [l for l in open("mutant.log") if l.startswith("e:")][:3]
print("####", "BROKEN" if broken else "CAUGHT" if failed else "MISSED", "|", name, "|", len(failed), failed[:3], broken, flush=True)
open(path, "w").write(s)
