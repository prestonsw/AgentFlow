import asyncio

import pytest

from agentflow.checks import Unreachable, _check_public, check_quote, html_text, match_quote

PAGE = ("In the third quarter, net price per prescription fell 12.5 percent from a year earlier, "
        "the company said. It did not expect prices to recover before 2028.")


@pytest.mark.parametrize("quote, status", [
    ("net price per prescription fell 12.5 percent from a year earlier", "found"),
    ("Net price per prescription fell 12.5 percent — from a year earlier", "found"),
    ("net price per prescription fell ... the company said", "found"),
    ("the company said ... net price per prescription fell", "not_found"),   # out of order
    ("net price per prescription fell 125 percent from a year earlier", "not_found"),
    ("net price per prescription rose 14 percent from a year earlier", "not_found"),
    ("prices will collapse next year according to the chief executive", "not_found"),
    ("fell 12.5 percent", "not_found"),                                      # too short to prove anything
])
def test_match_quote(quote, status):
    assert match_quote(quote, PAGE) == status


def test_a_small_slip_is_partial_and_never_found():
    slip = ("In the third quarter, net price per prescription fell 12.5 percent from a year earlier, "
            "the company said. It did not expect prices to improve before 2028.")
    assert match_quote(slip, PAGE) == "partial"


def test_quotes_across_tags_and_entities():
    page = "<style>x{}</style><p>Prices <b>fel</b>l by 5&nbsp;percent&mdash;twice</p><script>no</script>"
    assert match_quote("prices fell by 5 percent twice", html_text(page)) == "found"


def test_unreadable_pages_are_not_called_missing():
    def blocked(url):
        raise Unreachable("the site answered 403")

    async def both():
        return (await check_quote("https://a.example", "some words that matter here", blocked),
                await check_quote("https://a.example", "some words that matter here", lambda u: "Enable JavaScript"))

    first, second = asyncio.run(both())
    assert first == {"status": "unreachable", "note": "the site answered 403"}
    assert second["status"] == "unreachable"


@pytest.mark.parametrize("url", ["http://127.0.0.1/x", "http://localhost:8080", "http://169.254.169.254/latest",
                                 "http://[::1]/", "http://10.0.0.4/", "file:///etc/passwd", "ftp://example.com/a"])
def test_private_addresses_are_never_opened(url):
    with pytest.raises(Unreachable):
        _check_public(url)
