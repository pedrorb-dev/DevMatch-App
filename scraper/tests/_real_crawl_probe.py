"""Crawl real mínimo para el test de integración de ``ScrapeRunStats`` (SPEC 13).

Twisted solo permite arrancar el reactor una vez por proceso, así que este
módulo se ejecuta en un subproceso desde ``test_run_spiders.py``. Ejercita
``run_spiders.main()`` con un ``CrawlerProcess`` real, sin red ni Supabase:

- Un spider mínimo que emite items desde un ``data:`` URI.
- Un pipeline que se instancia vía ``from_crawler`` (como el de Supabase) y
  registra altas, actualizaciones y fallos en el ``ScrapeRunStats`` compartido.

Con el bug anterior (``Crawler.__init__`` clonaba los settings con un
``deepcopy``), el pipeline contabilizaba en una copia y ``main()`` leía ceros.
Imprime ``RESULT {json}`` con lo que observó el proceso.
"""

import json

import scrapy
from scrapy.settings import Settings

import run_spiders
from job_scraper.utils.query_builder import ProfileLoadResult


# Identidades del stats que ve cada instancia del pipeline. Sirve para probar
# que es el mismo objeto que evalúa main() y no una copia.
PIPELINE_STATS_IDS = []


class MiniItem(scrapy.Item):
    url = scrapy.Field()
    outcome = scrapy.Field()  # "insert" | "update" | "failure"


class MiniSpider(scrapy.Spider):
    """Spider sin red: su único request apunta a un ``data:`` URI."""

    name = "mini"

    def start(self):
        async def gen():
            yield scrapy.Request(
                "data:text/html,<html><body>mini</body></html>",
                callback=self.parse,
            )

        return gen()

    def parse(self, response):
        yield MiniItem(url="https://example.invalid/nueva-1", outcome="insert")
        yield MiniItem(url="https://example.invalid/nueva-2", outcome="insert")
        yield MiniItem(url="https://example.invalid/existente", outcome="update")
        yield MiniItem(url="https://example.invalid/falla", outcome="failure")


class MiniUpsertPipeline:
    """Sustituto en memoria de ``SupabaseUpsertPipeline``."""

    def __init__(self, stats):
        PIPELINE_STATS_IDS.append(id(stats))
        self.stats = stats

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler.settings.get("SCRAPE_RUN_STATS"))

    def process_item(self, item, spider):
        if item["outcome"] == "failure":
            self.stats.record_failure(spider.name)
        else:
            self.stats.record(
                spider.name, item["url"], is_new=item["outcome"] == "insert"
            )
        return item


def build_settings():
    return Settings(
        {
            "ITEM_PIPELINES": {"__main__.MiniUpsertPipeline": 100},
            # Sin credenciales: el pipeline de prueba no toca Supabase.
            "SUPABASE_URL": "",
            "SUPABASE_SERVICE_ROLE_KEY": "",
            "LOG_LEVEL": "ERROR",
            "TWISTED_REACTOR": "twisted.internet.asyncioreactor.AsyncioSelectorReactor",
        }
    )


def main():
    settings = build_settings()

    # Solo se sustituyen las dependencias externas (Supabase/notificaciones):
    # CrawlerProcess, settings, pipelines y reactor son los reales.
    run_spiders.SPIDERS = (("mini", MiniSpider),)
    run_spiders.get_project_settings = lambda: settings
    run_spiders.load_user_profiles = lambda **kwargs: ProfileLoadResult(
        rows=[{"stack": ["Python"], "experiencia_anos": 2}],
        status="injected",
        detail="perfiles de prueba en memoria",
    )
    run_spiders.notify_full_matches = lambda *args, **kwargs: 0

    exit_code = run_spiders.main()

    stats = settings.get("SCRAPE_RUN_STATS")
    result = {
        "exit_code": exit_code,
        "shared_stats_id": id(stats),
        "pipeline_stats_ids": PIPELINE_STATS_IDS,
        "inserted": stats.inserted,
        "updated": stats.updated,
        "failed_upserts": stats.failed_upserts,
        "by_spider": stats.by_spider,
        "summary": stats.summary(),
    }
    print("RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
