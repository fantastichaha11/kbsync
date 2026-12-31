import httpx
import pytest

from kbsync.scrape.zendesk import ZendeskClient

BASE = "https://hc.test/api"


def article(id_: int, *, draft: bool = False) -> dict:
    return {
        "id": id_,
        "title": f"Article {id_}",
        "body": "<p>hello</p>",
        "html_url": f"https://hc.test/hc/en-us/articles/{id_}",
        "updated_at": "2026-01-01T00:00:00Z",
        "section_id": 10,
        "label_names": [],
        "draft": draft,
        "unused_field": "should be ignored",  # verify extra="ignore"
    }


def page(items: list[dict], next_page: str | None = None) -> httpx.Response:
    return httpx.Response(200, json={"articles": items, "next_page": next_page})


@pytest.fixture
def client() -> ZendeskClient:
    return ZendeskClient(
        BASE, retry_wait=0
    )  # retry_wait=0: tests don't wait for backoff


def test_follows_next_page_until_exhausted(respx_mock, client):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page") == "2":
            return page([article(3)])
        return page(
            [article(1), article(2)], next_page=f"{BASE}/articles?page=2&per_page=100"
        )

    respx_mock.get(f"{BASE}/articles").mock(side_effect=handler)

    assert [a.id for a in client.articles()] == [1, 2, 3]


def test_retries_on_429_then_succeeds(respx_mock, client):
    route = respx_mock.get(f"{BASE}/articles").mock(
        side_effect=[httpx.Response(429), page([article(1)])]
    )

    assert [a.id for a in client.articles()] == [1]
    assert route.call_count == 2


def test_gives_up_after_max_attempts(respx_mock, client):
    route = respx_mock.get(f"{BASE}/articles").mock(return_value=httpx.Response(503))

    with pytest.raises(httpx.HTTPStatusError):
        list(client.articles())
    assert route.call_count == 5  # matches max attempts configured in tenacity


def test_does_not_retry_client_errors(respx_mock, client):
    route = respx_mock.get(f"{BASE}/articles").mock(return_value=httpx.Response(404))

    with pytest.raises(httpx.HTTPStatusError):
        list(client.articles())
    assert route.call_count == 1


def test_skips_drafts(respx_mock, client):
    respx_mock.get(f"{BASE}/articles").mock(
        return_value=page([article(1), article(2, draft=True), article(3)])
    )

    assert [a.id for a in client.articles()] == [1, 3]


def test_limit_stops_before_fetching_next_page(respx_mock, client):
    requested: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.params.get("page"))
        return page(
            [article(1), article(2)], next_page=f"{BASE}/articles?page=2&per_page=100"
        )

    respx_mock.get(f"{BASE}/articles").mock(side_effect=handler)

    assert [a.id for a in client.articles(limit=2)] == [1, 2]
    assert len(requested) == 1  # page 2 must not be requested


def test_counts_and_skips_malformed_articles(respx_mock, client):
    broken = article(2)
    del broken["html_url"]  # required field missing -> fails validation
    respx_mock.get(f"{BASE}/articles").mock(
        return_value=page([article(1), broken, article(3)])
    )

    assert [a.id for a in client.articles()] == [1, 3]
    assert client.invalid_count == 1


def test_sends_json_accept_header(respx_mock, client):
    route = respx_mock.get(f"{BASE}/articles").mock(return_value=page([]))

    list(client.articles())

    assert route.calls.last.request.headers["accept"] == "application/json"


def test_breadcrumb_resolves_and_tolerates_unknown_section(respx_mock, client):
    respx_mock.get(f"{BASE}/sections").mock(
        return_value=httpx.Response(
            200,
            json={
                "sections": [{"id": 10, "name": "Apps", "category_id": 1}],
                "next_page": None,
            },
        )
    )
    respx_mock.get(f"{BASE}/categories").mock(
        return_value=httpx.Response(
            200, json={"categories": [{"id": 1, "name": "Content"}], "next_page": None}
        )
    )

    assert client.breadcrumb(10) == "Content › Apps"
    assert client.breadcrumb(999) == ""  # does not raise
