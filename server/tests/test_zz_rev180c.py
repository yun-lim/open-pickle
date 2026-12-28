"""#180 검토용 재현 셋째. 커밋하지 않는다."""
import email, io
from email import policy
import base64
from PIL import Image
from app.files import FileRecord
from app.tools.files import made_files
from .test_google_mail import ACCOUNT, KIM, google, part  # noqa: F401
from .test_google_mail import *  # noqa
from .test_google_mail import connected, google, part, ACCOUNT, KIM  # noqa: F401

def test_the_photo_comes_back_through_mail(connected, google):  # noqa: F811
    out = io.BytesIO(); Image.new("RGB", (300, 200), "white").save(out, "JPEG")
    photo = FileRecord(id="file_photo", name="주문 확인.jpg", mime="image/jpeg", kind="image", size=len(out.getvalue()), data=out.getvalue(), width=300, height=200)
    runtime = connected.app.state.runtime
    connected.portal.call(runtime.store.add_file, photo)
    names = [t.spec.name for t in runtime.tools.tools if t.spec.name.startswith("gmail")]
    print("MAIL TOOLS", names)
    write = next(n for n in names if n not in ("gmail_search", "gmail_read", "gmail_read_attachment"))
    tool = runtime.tools.get(write)
    arguments = {"to": [f"김대리 <{KIM}>"], "subject": "화면", "body": "보냅니다", "attachments": [{"file_id": "file_photo", "name": "주문 확인.jpg"}]}
    async def go():
        made_files.set([])
        if tool.check: await tool.check(arguments)
        print("MAIL ASKS", tool.risk, tool.describe(arguments) if tool.describe else "")
        await tool.handler(arguments)
        letter = email.message_from_bytes(base64.urlsafe_b64decode(list(google.drafts.values())[-1]["raw"]), policy=policy.default)
        sent = next(letter.iter_attachments())
        data = sent.get_content()
        google.files["a1"] = data
        google.receive("m5", ACCOUNT, "화면", part("text/plain", "보냅니다"), {**part("image/jpeg", "", name="주문 확인.jpg"), "body": {"attachmentId": "a1", "size": len(data)}}, thread="t5")
        result = await runtime.tools.get("gmail_read_attachment").handler({"message_id": "m5", "name": "주문 확인.jpg"})
        print("MAIL MODEL GETS", len(result.images), "images", result.text)
    connected.portal.call(go)
