import pytest
from scrapy.http import HtmlResponse, Request

from job_scraper.budget import RequestBudget
from job_scraper.spiders.computrabajo_spider import ComputrabajoSpider
from job_scraper.spiders.getonbrd_spider import GetOnBrdSpider
from job_scraper.spiders.hireline_spider import HirelineSpider
from job_scraper.utils.query_builder import SearchQueryBuilder


def make_builder(tech_count=12):
    return SearchQueryBuilder(
        rows=[
            {
                "stack": [f"Tech{i}" for i in range(tech_count)],
                "experiencia_anos": 2,
            }
        ]
    )


def make_listing_response(url):
    request = Request(url, meta={"page": 1, "base_url": url})
    return HtmlResponse(url=url, body="<html></html>", encoding="utf-8", request=request)


# --- RequestBudget ----------------------------------------------------------


def test_budget_acomoda_hasta_el_limite():
    budget = RequestBudget(3)

    assert [budget.acquire() for _ in range(3)] == [True, True, True]
    assert budget.acquire() is False
    assert budget.used == 3
    assert budget.remaining == 0


def test_budget_no_consume_al_rechazar():
    budget = RequestBudget(1)

    assert budget.acquire() is True
    assert budget.acquire() is False
    assert budget.acquire(5) is False
    assert budget.used == 1


def test_budget_remaining_y_repr():
    budget = RequestBudget(2)
    budget.acquire()

    assert budget.remaining == 1
    assert repr(budget) == "RequestBudget(used=1, limit=2)"


@pytest.mark.parametrize("limit", [-1, -5])
def test_budget_limite_negativo(limit):
    with pytest.raises(ValueError):
        RequestBudget(limit)


# --- rotación diaria de las búsquedas --------------------------------------


def test_start_requests_rota_las_búsquedas_segun_el_dia(monkeypatch):
    monkeypatch.setenv("SCRAPE_DAY", "1")
    spider = HirelineSpider(budget=RequestBudget(40))
    builder = make_builder(tech_count=12)
    spider.query_builder = builder
    all_urls = builder.build_urls("hireline")

    requests = list(spider.start_requests())

    assert [request.url for request in requests] == all_urls[5:10]


# --- reparto entre spiders --------------------------------------------------


@pytest.mark.parametrize(
    "spider_cls",
    [HirelineSpider, ComputrabajoSpider, GetOnBrdSpider],
)
def test_start_requests_respeta_listing_url_limit(spider_cls):
    spider = spider_cls(budget=RequestBudget(40))
    spider.query_builder = make_builder()

    requests = list(spider.start_requests())

    assert len(requests) == spider.LISTING_URL_LIMIT


@pytest.mark.parametrize(
    "spider_cls",
    [HirelineSpider, ComputrabajoSpider, GetOnBrdSpider],
)
def test_start_requests_se_detiene_al_agotar_presupuesto(spider_cls):
    budget = RequestBudget(2)
    spider = spider_cls(budget=budget)
    spider.query_builder = make_builder()

    requests = list(spider.start_requests())

    assert len(requests) == 2
    assert budget.remaining == 0


def test_request_budget_puede_compartirse_entre_spiders():
    budget = RequestBudget(3)

    first = HirelineSpider(budget=budget)
    first.query_builder = make_builder()
    second = ComputrabajoSpider(budget=budget)
    second.query_builder = make_builder()
    third = GetOnBrdSpider(budget=budget)
    third.query_builder = make_builder()

    assert len(list(first.start_requests())) == 3
    assert len(list(second.start_requests())) == 0
    assert len(list(third.start_requests())) == 0
    assert budget.used == 3


@pytest.mark.parametrize("spider_cls", [ComputrabajoSpider, GetOnBrdSpider])
def test_parse_no_pide_mas_fichas_que_max_details_per_page(monkeypatch, spider_cls):
    spider = spider_cls(budget=RequestBudget(40))
    spider.query_builder = make_builder(tech_count=1)
    jobs = [
        {"url": f"https://example.com/ficha/{i}", "title": "Desarrollador"}
        for i in range(10)
    ]
    monkeypatch.setattr(spider, "_extract_card_jobs", lambda response: jobs)

    requests = list(spider.parse(make_listing_response("https://example.com/listado")))
    details = [request for request in requests if "/ficha/" in request.url]

    assert len(details) == spider.MAX_DETAILS_PER_PAGE
    assert len(requests) == spider.MAX_DETAILS_PER_PAGE + 1  # una petición de página 2
    assert spider.max_pages == 2


def test_parse_hireline_no_pide_mas_fichas_que_max_details_per_page():
    class FakeSelectorList:
        def get(self):
            return None

        def getall(self):
            return []

    class FakeCard:
        def __init__(self, index):
            self.attrib = {"href": f"/empleo/{index}"}

        def css(self, selector):
            return FakeSelectorList()

    class FakeResponse:
        url = "https://hireline.io/mx/empleos?k=Tech0"
        meta = {"page": 1, "base_url": url}

        def css(self, selector):
            return [FakeCard(i) for i in range(10)] if selector == "a.hl-vacancy-card" else []

        def urljoin(self, href):
            return f"https://hireline.io{href}"

    spider = HirelineSpider(budget=RequestBudget(40))
    spider.query_builder = make_builder(tech_count=1)

    requests = list(spider.parse(FakeResponse()))
    details = [request for request in requests if "/empleo/" in request.url]

    assert len(details) == spider.MAX_DETAILS_PER_PAGE
    assert len(requests) == spider.MAX_DETAILS_PER_PAGE + 1  # una petición de página 2


# --- reparto del total entre spiders ---------------------------------------


@pytest.mark.parametrize(
    ("total", "expected"),
    [
        (40, [14, 13, 13]),
        (9, [3, 3, 3]),
        (2, [1, 1, 0]),
    ],
)
def test_allocate_budgets_no_pierde_peticiones(total, expected):
    from run_spiders import SPIDERS, allocate_budgets

    budgets = allocate_budgets(total, len(SPIDERS))

    assert budgets == expected
    assert sum(budgets) == total


# --- OCC fuera del run ------------------------------------------------------


def test_occ_no_esta_en_el_run():
    from run_spiders import SPIDERS

    assert [name for name, _ in SPIDERS] == ["hireline", "computrabajo", "getonbrd"]
