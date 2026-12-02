from types import SimpleNamespace

from job_scraper.spiders.hireline_spider import HirelineSpider
from job_scraper.utils.query_builder import ProfileLoadResult, SearchQueryBuilder


def _profile_load(rows=None, status="ok", detail="carga de test"):
    return ProfileLoadResult(
        rows=rows if rows is not None else [{"stack": ["Python"], "experiencia_anos": 2}],
        status=status,
        detail=detail,
    )


def _fail_from_settings(_settings):
    raise AssertionError("el spider no debe consultar Supabase si hay perfiles precargados")


# --- perfiles compartidos del run (SPEC 13) --------------------------------


def test_spider_usa_perfiles_precargados_sin_consultar_supabase(monkeypatch):
    profile_load = _profile_load()
    monkeypatch.setattr(SearchQueryBuilder, "from_settings", _fail_from_settings)

    spider = HirelineSpider(profile_load=profile_load)

    assert spider.query_builder.stack == ["Python"]
    assert spider.query_builder.profile_load is profile_load


def test_spider_preserva_estado_de_carga_fallida():
    profile_load = _profile_load(rows=[], status="query_error", detail="boom")

    spider = HirelineSpider(profile_load=profile_load)

    assert spider.query_builder.profile_load is profile_load
    assert spider.query_builder.build_urls("hireline") == [
        "https://hireline.io/mx/empleos-de-trainee",
        "https://hireline.io/mx/empleos-de-becario-ti",
    ]


def test_spider_lee_perfiles_del_setting_compartido(monkeypatch):
    profile_load = _profile_load()
    settings = SimpleNamespace(
        get=lambda name, default=None: profile_load
        if name == "SCRAPE_PROFILE_LOAD"
        else default
    )
    monkeypatch.setattr(SearchQueryBuilder, "from_settings", _fail_from_settings)

    spider = HirelineSpider()
    spider.crawler = SimpleNamespace(settings=settings)

    assert spider.profile_load is profile_load
    assert spider.query_builder.profile_load is profile_load
