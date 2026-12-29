"""대화형 브라우저에서 사람이 직접 해야 하는 확인 화면(캡차, 인증번호)이 보이는지 찾는다.

글에 captcha 같은 낱말이 있는 것만으로는 멈추지 않는다. 아직 풀지 않은 확인 위젯이 보이거나, 확인을
요구하는 짧은 글 바로 곁에 빈 칸(로봇 확인은 버튼도)이 있을 때만 찾은 것으로 본다. 풀거나 우회하지 않는다.

사용자가 볼트에 맡긴 인증 앱의 코드를 넣어도 되는 칸인지도 가린다(asks_app_code). 문자나 메일로 보낸 번호를 묻는
칸, 로봇 확인이 함께 있는 화면은 아니다.
"""
from __future__ import annotations

import re
from typing import Any

from .browser_worker import _content_frames

# 확인 위젯은 다른 사이트의 iframe 이다. 화면에 배지만 보이고 묻지 않는 것(size=invisible)은 뺀다.
WIDGET = re.compile(
    r"https://(?:[\w.-]+\.)?(?:google\.com|recaptcha\.net)/recaptcha/(?:api2|enterprise)/(?:anchor|bframe)"
    r"|https://(?:[\w.-]+\.)?hcaptcha\.com/"
    r"|https://challenges\.cloudflare\.com/"
    r"|https://(?:[\w.-]+\.)?(?:arkoselabs|funcaptcha)\.com/"
)
MIN_WIDGET_PIXELS = 30
# find_human_check 가 찾은 것 가운데 인증 앱의 코드를 물을 수 있는 것
CODE_CHECKS = ("인증번호", "2단계 인증")

# 사용자가 위젯을 풀면 부모 페이지의 숨은 칸에 값이 들어간다.
SOLVED_JS = """
() => [...document.querySelectorAll(
  '[name="g-recaptcha-response"], [name="h-captcha-response"], [name="cf-turnstile-response"]'
)].some(el => el.value)
"""

# 로봇 확인과 인증번호가 함께 보이면 로봇 확인이다. 칸(target)을 주면, 무엇을 찾았는지 대신 그 칸이 인증 앱의 코드를 묻는지
# 답한다. 틀린 코드가 남아 있는 칸도 본다.
ASKS_JS = r"""
(target = null) => {
  const ROBOT = /로봇이 ?아닙니다|로봇이 ?아님|not a robot|are you (a robot|human)|you are (a )?human/i;
  const CODES = [
    // "reCAPTCHA 로 보호됩니다" 는 안내일 뿐이라 captcha 만 따로 쓴 것만 본다.
    ['자동입력 방지 문자', /자동 ?(입력|가입|등록|로그인) ?방지|보안 ?문자|\bcaptcha\b/i],
    ['인증번호', /인증 ?(번호|코드)|(확인|보안) ?코드|일회용 ?(비밀번호|번호)|\botp\b/i],
    ['인증번호', /(verification|security|authentication|one-time) (code|password)|\d-digit code/i],
    ['2단계 인증', /2 ?단계 ?인증|two[- ]factor|2-step verification/i],
  ];
  const shown = el => {
    const rect = el.getBoundingClientRect(), style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && rect.right + scrollX > 0 && rect.bottom + scrollY > 0 &&
      style.visibility !== 'hidden' && !el.disabled;
  };
  const words = el => [el.placeholder, el.getAttribute('aria-label'), el.title, el.name].join(' ');
  // 카드 뒷면의 보안코드, 쿠폰 번호, 검색어는 사용자인지 확인하는 칸이 아니다.
  const COUPON = /쿠폰|할인|추천|초대|상품권|기프트|coupon|promo|voucher|gift|referral|invit/i;
  const PERSON = /인증|일회용|\botp\b|one-time|authentication|verification|factor/i;
  const isCard = el => /^cc-/.test(el.autocomplete) || /카드 ?번호|card ?number/i.test(
    words(el) + [...(el.labels || [])].map(label => label.innerText).join(' '));
  const ordinary = (text, el) => !PERSON.test(text) && (COUPON.test(text) ||
    [...(el.form || document).querySelectorAll('input')].some(isCard));
  const isSearch = el => el.name === 'q' || /검색|search/i.test(words(el)) || !!el.closest('[role=search]');
  const emptyField = el => el.matches('input') && (!el.value || el === target) && !el.readOnly &&
    ['text', 'tel', 'number', 'password'].includes(el.type);
  const robotControl = el => el.type === 'checkbox' ? !el.checked :
    emptyField(el) || el.matches('button, [role=button], [role=checkbox], input[type=submit], input[type=button]');
  const APP = /(?:인증|otp)(?:용)? ?(?:앱|어플|애플리케이션)|google otp|authenticat(?:or|ion app)|totp/i;
  // 번호를 받는 곳. "영문자", "6자리 문자", "보안 문자" 는 글자를 말한다.
  const PLACE = new RegExp([
    /(?<![가-힣]|보안 ?)문자(?! ?(?:\d|열|와|및|[·,]|또는 ?숫자|(?:를|로) ?(?:입력|된|구성)))|휴대 ?(?:폰|전화)|핸드폰/,
    /(?:알림|카|카카오)톡|톡(?:으로|에|을)|(?:메일|전화|톡) ?인증|sms|mms|\bars\b/,
    /\btext(?:ed)? (?:message|you)|\btexted\b|whatsapp/,
  ].map(one => one.source).join('|'), 'i');
  // 계정이나 연락처로도 적으므로, 같은 줄에 번호를 보내거나 받는다는 말이 있을 때만 본다.
  const REACH = /메일|메시지|전화|e-?mail|inbox|\b(?:phone|messages?|call(?:ed)?|text(?:s|ed)?)\b/i;
  const TOLD = /인증 ?(?:번호|코드)|코드|보[내냈낸]|발송|전송|받|수신|도착|들은|확인 ?(?:하|해)|\bcode\b|\bcheck\b|receiv/i;
  const SENT = new RegExp([
    /보냈습니다|보냈어요|보내 ?드렸|(?:발송|전송)(?:했|하였|됐|되었|된|한|해 ?드렸)/,
    /\b(?:we|we've|we have|was|been|just) (?:just )?(?:sent|emailed)|\bsent (?:to|you|via|by|a|an|the)\b/,
  ].map(one => one.source).join('|'), 'i');
  // 010-****-1234, k***@example.com
  const MASKED = /01[016-9][-. )]*(?:[*•●]|\d{3,4}[-. ])|[*•●]{2,}[-. ]?\d{2,4}(?!\d)|[*•●]{2,}[\w.*•●]*@/;
  // "고객센터 1588-0000" 은 번호를 받는 곳이 아니다.
  const CONTACT = /고객|문의|상담|대표 ?(?:번호|전화)|\b1[5-8]\d\d-?\d{4}\b|\b0(?:2|[3-7]\d)[-)] ?\d{3,4}-\d{4}|\b(?:support|contact|help)\b/i;
  const elsewhere = text => MASKED.test(text) || text.split('\n').some(line => SENT.test(line) ||
    !CONTACT.test(line) && (PLACE.test(line) || REACH.test(line) && TOLD.test(line)));
  const AGAIN = /재 ?(?:전송|발송|요청)|다시 ?(?:보내|받기)|^(?:인증 ?)?(?:번호|코드) ?(?:받기|발송|요청)|resend|send (?:it )?again/i;
  // "문자로 받기", "인증 앱으로 확인하기" 처럼 다른 방법으로 바꾸는 것은 지금 묻는 번호의 이야기가 아니다.
  const fromApp = () => {
    let box = target.parentElement;
    for (let up = box; up && up.innerText.length <= 1500; up = up.parentElement) box = up;
    const links = [...box.querySelectorAll('a, button, [role=button], [role=link], [role=tab]')];
    if (links.some(el => shown(el) && AGAIN.test(el.innerText.trim()))) return false;
    const near = [...box.querySelectorAll('footer'), ...links].reduce((text, el) => text.replace(el.innerText, ' '), words(target) + ' ' + box.innerText);
    return !/\bcv[cv]2?\b/i.test(near) && (APP.test(near) || !elsewhere(near));
  };
  let first = null;
  const found = (code, fields) => {
    if (!target) first = first || code[0];
    else if (fields.includes(target)) first = !isSearch(target) && fromApp();
  };

  for (const el of document.querySelectorAll('input')) {
    if (!emptyField(el) || !shown(el)) continue;
    const sure = el.autocomplete === 'one-time-code' ? CODES[1] : /captcha/i.test(el.name) ? CODES[0] : null;
    const asked = sure || CODES.find(([, pattern]) => pattern.test(words(el)));
    if (!asked || !(sure || asked === CODES[0] || !ordinary(words(el), el))) continue;
    if (asked === CODES[0]) return target ? false : asked[0];
    found(asked, [el]);
  }

  const walker = document.createTreeWalker(document.body || document, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const text = walker.currentNode.nodeValue.trim();
    if (text.length < 2 || text.length > 100) continue;
    const robot = ROBOT.test(text), code = CODES.find(([, pattern]) => pattern.test(text));
    let box = walker.currentNode.parentElement;
    if (!(robot || code) || !box || !shown(box)) continue;
    if (box.closest('a, nav, header, footer, script, style, noscript, option')) continue;
    // "인증번호 받기" 버튼은 아직 넣으라는 말이 아니다.
    if (!robot && box.closest('button, [role=button]')) continue;
    // 글과 같은 작은 묶음 안에 사용자가 채우거나 누를 것이 있는지 본다. 긴 글의 일부면 멈추지 않는다.
    for (let up = 0; up < 5 && box && box.innerText.length <= 400; up++, box = box.parentElement) {
      const controls = [...box.querySelectorAll('input, button, [role=button], [role=checkbox]')]
        .filter(el => shown(el) && !el.closest('nav, header, footer'));
      if (robot && controls.some(robotControl)) return target ? false : '로봇이 아닌지 확인';
      const fields = controls.filter(el => emptyField(el) && !isSearch(el) &&
        (code === CODES[0] || !ordinary(text, el)));
      if (!code || !fields.length) continue;
      // 로그인 폼 곁의 "2단계 인증을 켜세요" 같은 안내는 지금 입력하라는 말이 아니다.
      if (code !== CODES[0] && fields.length > 1 && fields.some(el => el.type === 'password')) break;
      if (code === CODES[0]) return target ? false : code[0];
      found(code, fields);
      if (first !== null) break;
    }
  }
  return target ? Boolean(first) : first;
}
"""


async def _widget_waits(frame: Any) -> bool:
    if "size=invisible" in frame.url:
        return False
    element = await frame.frame_element()
    box = await element.bounding_box() if await element.is_visible() else None
    if box is None or min(box["width"], box["height"]) < MIN_WIDGET_PIXELS or box["y"] + box["height"] <= 0:
        return False
    return not await frame.parent_frame.evaluate(SOLVED_JS)


async def asks_app_code(field: Any) -> bool:
    """이 칸이 인증 앱의 코드를 묻는지. 문자나 메일로 보냈다는 번호이거나 알 수 없으면 거짓이다."""
    from playwright.async_api import Error as PlaywrightError

    try:
        return await field.evaluate(ASKS_JS)
    except PlaywrightError:
        return False


async def find_human_check(page: Any) -> str | None:
    """사용자가 직접 해야 하는 확인이 보이면 무엇인지, 없으면 None."""
    from playwright.async_api import Error as PlaywrightError

    for frame in page.frames:
        if frame.parent_frame is None or not WIDGET.match(frame.url):
            continue
        try:
            if await _widget_waits(frame):
                return "캡차"
        except PlaywrightError:
            continue
    code = None
    for frame in await _content_frames(page):
        try:
            asked = await frame.evaluate(ASKS_JS)
        except PlaywrightError:
            continue
        if asked and asked not in CODE_CHECKS:
            return asked
        code = code or asked
    return code
