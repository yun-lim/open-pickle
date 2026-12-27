"""대화형 브라우저에서 사람이 직접 해야 하는 확인 화면(캡차, 인증번호)이 보이는지 찾는다.

글에 captcha 같은 낱말이 있는 것만으로는 멈추지 않는다. 아직 풀지 않은 확인 위젯이 보이거나, 확인을
요구하는 짧은 글 바로 곁에 빈 칸(로봇 확인은 버튼도)이 있을 때만 찾은 것으로 본다. 풀거나 우회하지 않는다.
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

# 사용자가 위젯을 풀면 부모 페이지의 숨은 칸에 값이 들어간다.
SOLVED_JS = """
() => [...document.querySelectorAll(
  '[name="g-recaptcha-response"], [name="h-captcha-response"], [name="cf-turnstile-response"]'
)].some(el => el.value)
"""

ASKS_JS = r"""
() => {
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
  const emptyField = el => el.matches('input') && !el.value && !el.readOnly &&
    ['text', 'tel', 'number', 'password'].includes(el.type);
  const robotControl = el => el.type === 'checkbox' ? !el.checked :
    emptyField(el) || el.matches('button, [role=button], [role=checkbox], input[type=submit], input[type=button]');

  for (const el of document.querySelectorAll('input')) {
    if (!emptyField(el) || !shown(el)) continue;
    if (el.autocomplete === 'one-time-code') return '인증번호';
    if (/captcha/i.test(el.name)) return CODES[0][0];
    const asked = CODES.find(([, pattern]) => pattern.test(words(el)));
    if (asked && (asked === CODES[0] || !ordinary(words(el), el))) return asked[0];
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
      if (robot && controls.some(robotControl)) return '로봇이 아닌지 확인';
      const fields = controls.filter(el => emptyField(el) && !isSearch(el) &&
        (code === CODES[0] || !ordinary(text, el)));
      if (!code || !fields.length) continue;
      // 로그인 폼 곁의 "2단계 인증을 켜세요" 같은 안내는 지금 입력하라는 말이 아니다.
      if (code !== CODES[0] && fields.length > 1 && fields.some(el => el.type === 'password')) break;
      return code[0];
    }
  }
  return null;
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
    for frame in await _content_frames(page):
        try:
            asked = await frame.evaluate(ASKS_JS)
        except PlaywrightError:
            continue
        if asked:
            return asked
    return None
