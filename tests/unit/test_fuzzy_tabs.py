from jarvis_core.skills.browser import fuzzy_tab_title

TABS = "\n".join([
    "1 | Jarvis: menu-bar voice assistant - GitHub | https://github.com/kelyonn/jarvis",
    "2 | Inbox (4) - Gmail | https://mail.google.com/mail/u/0/",
    "3 | Next video - YouTube | https://www.youtube.com/watch?v=abc",
])


class Ctx:
    async def osa(self, *args):
        return TABS


async def test_a_misheard_tab_name_still_finds_the_tab():
    assert await fuzzy_tab_title(Ctx(), "Safari", "jarvus github") == "Jarvis: menu-bar voice assistant - GitHub"
    assert await fuzzy_tab_title(Ctx(), "Safari", "g mail") == "Inbox (4) - Gmail"


async def test_nonsense_matches_nothing():
    assert await fuzzy_tab_title(Ctx(), "Safari", "clpse") is None
    assert await fuzzy_tab_title(Ctx(), "Safari", "I'm fine") is None
