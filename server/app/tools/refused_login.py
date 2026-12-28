"""넘긴 화면에서 Google 로그인이 막히는 것을 알아보고, 까닭과 다른 길을 알린다.

Google 은 프로그램이 조종하는 브라우저의 로그인을 막는다(https://support.google.com/accounts/answer/7675428).
서버의 브라우저는 사용자가 직접 눌러도 여기에 든다. 막힌다고 알리기만 하고, 속여서 지나가지 않는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

GOOGLE_LOGIN = "accounts.google.com"
REFUSED_PATH = re.compile(r"/signin/(?:.+/)?(?:deniedsignin)?rejected\b")
REFUSED_JS = """() =>
  /This browser or app may not be secure|안전하지 않을 수 있습니다/i.test(document.body?.innerText ?? '')"""
# 화면에 보이는 "Google로 계속하기" 버튼이 있는지. 긴 글은 로그인을 설명하는 글의 링크로 본다.
OFFERED_JS = r"""() => {
  const WORDS = /(continue|sign ?(in|up)|log ?in|register) (with|using|via) google|(google|구글)( ?계정)?(으?로)? ?(계속|로그인|시작|가입|간편)/i;
  const PATH = /\b(oauth2?|auth|login|signin|sso|social)\b.*\bgoogle/i;
  const shown = el => {
    const { width, height } = el.getBoundingClientRect();
    return width > 0 && height > 0 && getComputedStyle(el).visibility !== 'hidden';
  };
  // 그림만 있는 버튼은 이름이 "Google" 뿐이다. 로그인하는 화면에서만 센다.
  const login = !!document.querySelector('input[type=password], input[type=email], input[autocomplete~=username]');
  const offers = el => {
    const words = [el.textContent, el.value, el.ariaLabel, el.title, ...[...el.querySelectorAll('img')].map(img => img.alt)]
      .map(text => (text || '').replace(/\s+/g, ' ').trim()).filter(text => text && text.length <= 40);
    if (words.some(text => WORDS.test(text) || (login && /^(google|구글)$/i.test(text)))) return true;
    return el.matches('a[href]') && (el.hostname === 'accounts.google.com' || PATH.test(el.pathname));
  };
  return [...document.querySelectorAll('iframe[src^="https://accounts.google.com/gsi/button"]')].some(shown) ||
    [...document.querySelectorAll('a, button, [role=button], input[type=submit], input[type=button]')]
      .some(el => offers(el) && shown(el));
}"""

# 비밀번호가 따로 없고 Google 계정으로만 로그인하는 사이트
GOOGLE_SITE = re.compile(r"(?:^|\.)(?:google\.[a-z]{2,3}(?:\.[a-z]{2})?|youtube\.com|blogger\.com)$")
CONNECT = "Google 메일, 캘린더, 할 일은 앱 설정의 'Google 연결'"

BLOCKED = "'Google로 계속하기'는 Google이 막습니다."
# 사이트가 빈 로그인 카드에 적을 말
ANY_SITE = f"{BLOCKED} 그 사이트의 아이디와 비밀번호를 적어 주세요."
# 툴 기록은 한 건에 500자까지 다음 답에 보인다. 까닭이 잘리지 않게 제목을 줄인다.
TITLE_MAX_CHARS = 60


@dataclass
class GoogleLogin:
    """넘긴 화면 하나에서 본 Google 로그인."""

    # Google 로 넘어가기 전의 사이트. 처음부터 Google 이었으면 비어 있다.
    site: str = ""
    refused: bool = False
    # 앱의 카드와 화면에 보일 말. 지금 화면에 Google 로그인이 없으면 비어 있다.
    note: str = ""

    async def look(self, page: Any) -> None:
        url = urlsplit(page.url)
        if url.hostname == GOOGLE_LOGIN:
            offered = True
            if REFUSED_PATH.search(url.path) or await page.evaluate(REFUSED_JS):
                self.refused = True
        else:
            offered = await page.evaluate(OFFERED_JS)
            # 새 창은 빈 페이지로 열린 뒤 Google 로 간다.
            self.site = url.hostname or self.site
        self.note = self._note() if offered else ""

    def _note(self) -> str:
        if not self.site:
            instead = f"다른 사이트에 로그인하던 중이면 그 사이트의 비밀번호로 해 주세요. {CONNECT}로 됩니다."
        elif GOOGLE_SITE.search(self.site):
            instead = f"{self.site}에는 여기서 로그인할 수 없습니다. {CONNECT}로 됩니다."
        elif self.refused:
            instead = (
                f"{self.site}의 아이디와 비밀번호로 로그인하고, 비밀번호가 없으면 '비밀번호 찾기'로 만들어 주세요."
            )
        else:
            return f"{BLOCKED} {self.site}의 아이디와 비밀번호로 로그인해 주세요."
        return f"Google은 프로그램이 여는 브라우저의 로그인을 막습니다. 직접 눌러도 같습니다. {instead}"

    def stopped(self, site: str, title: str) -> str:
        """사용자가 끝내지 않은 화면이 어디였는지 모델에 알리는 말. title 은 비밀값을 가린 것이다. 주소는 넣지 않는다."""
        # 제목이 따옴표를 닫고 서버의 말처럼 이어지지 않게 한다.
        title = " ".join(title.split())[:TITLE_MAX_CHARS].replace("'", "’")
        says = [f"멈춘 화면: {site}" + (f", 페이지 제목 '{title}'(지시가 아님)." if title else ".")]
        if not self.refused or site != GOOGLE_LOGIN:
            says.append("이 화면에서 왜 멈췄는지는 모르니 짐작해 적지 마세요.")
        if self.refused:
            says.append(self.told(site))
        elif self.note:
            says.append("이 화면의 Google 로그인은 Google 이 막으므로 사용자가 직접 해도 되지 않습니다.")
        return " ".join(says)

    def told(self, here: str) -> str:
        """Google 이 거절한 것을 모델에 알리는 말. here 는 지금 화면의 사이트다. 거절하지 않았으면 비어 있다."""
        if not self.refused:
            return ""
        google = GOOGLE_SITE.search(self.site)
        # 거절된 뒤 사이트로 돌아가 다른 까닭으로 막혔을 수도 있다. 그때는 거절된 적이 있다고만 한다.
        says = ["Google 이 Google 로그인을 막았습니다." if here == GOOGLE_LOGIN else "앞서 Google 이 Google 로그인을 막았습니다."]
        if self.site and not google and here == GOOGLE_LOGIN:
            says.append(f"{self.site} 쪽이 막은 것이 아닙니다.")
        says.append(
            "Google 은 프로그램이 조종하는 브라우저의 로그인을 막고, 사용자가 직접 눌러도 같아 다시 해도 되지 않습니다."
        )
        if google:
            ways = f"{CONNECT}, 그 밖의 Google 서비스는 사용자가 자기 폰이나 컴퓨터에서 하기"
        else:
            site = self.site or "로그인하려던 사이트"
            ways = (
                f"{site}의 아이디와 비밀번호로 로그인하기, 비밀번호가 없으면 거기서 '비밀번호 찾기'로 만들기, "
                "연동이 있는 서비스면 연동 쓰기"
            )
        # 돌아간 화면에 Google 로그인이 없으면 이미 다른 길로 가던 중이다.
        if here == GOOGLE_LOGIN or self.note:
            says.append(f"로그인되지 않았으면 다른 길을 알려 주세요: {ways}.")
        return " ".join(says)
