"""Run every spider of the project sequentially from a single process.

The daily GitHub Actions workflow invokes this module (``python run_spiders.py``)
so one run covers every active source (Hireline, Computrabajo and Get on Board)
instead of separate ``scrapy crawl`` invocations. OCCMundial is excluded because
Cloudflare serves a managed challenge (HTTP 403) to Scrapy.

``CrawlerProcess`` is built to run crawlers in parallel, so the next spider is
only started from the previous crawl's deferred. That keeps the crawls
sequential while sharing settings, item pipelines and the reactor. A spider
that fails does not abort the run: the error is logged and the remaining
spiders still run, and ``main`` returns a non-zero exit code at the end. A run
that finishes with zero *new* vacantes also fails: upserts returning HTTP 200
may all be duplicates, which previously looked like a successful run.
"""

import logging
import os
import sys
from datetime import datetime, timezone

from scrapy.crawler import CrawlerProcess
from scrapy.utils.project import get_project_settings
from twisted.python.failure import Failure

from job_scraper.budget import RequestBudget
from job_scraper.notify import notify_full_matches
from job_scraper.stats import ScrapeRunStats
from job_scraper.utils.query_builder import load_user_profiles, summarize_profiles
from job_scraper.spiders.computrabajo_spider import ComputrabajoSpider
from job_scraper.spiders.getonbrd_spider import GetOnBrdSpider
from job_scraper.spiders.hireline_spider import HirelineSpider


logger = logging.getLogger(__name__)

DEFAULT_REQUEST_BUDGET = 120
MIN_BUDGET_PER_SPIDER = 20
DEFAULT_MIN_NEW_VACANCIES = 1

# OCC queda fuera del run: Cloudflare sirve un "managed challenge" (HTTP 403)
# que Scrapy no puede resolver desde la IP del runner de GitHub Actions.
SPIDERS = (
    ("hireline", HirelineSpider),
    ("computrabajo", ComputrabajoSpider),
    ("getonbrd", GetOnBrdSpider),
)


def allocate_budgets(total, count):
    """Reparte ``total`` peticiones entre ``count`` spiders sin perder ninguna."""
    base, remainder = divmod(total, count)
    return [base + (1 if index < remainder else 0) for index in range(count)]


def preload_profiles(settings):
    """Carga ``user_profiles`` una sola vez por run y reporta el resultado.

    El resultado (``ProfileLoadResult``) se pasa a cada spider para que no
    repitan la consulta y para que una carga fallida sea visible en lugar de
    confundirse con "no hay stack configurado".
    """
    result = load_user_profiles(
        supabase_url=settings.get("SUPABASE_URL"),
        supabase_key=settings.get("SUPABASE_SERVICE_ROLE_KEY"),
    )
    summary = summarize_profiles(result.rows)

    if result.ok:
        logger.info(
            "Perfiles precargados para el run: %s (%s)",
            summary.describe(),
            result.status,
        )
    else:
        logger.error(
            "Perfiles NO precargados (%s): %s. Los spiders no deben interpretar "
            "esto como 'sin stack configurado'.",
            result.status,
            result.detail,
        )
    return result


def main():
    settings = get_project_settings()
    stats = ScrapeRunStats()
    # El pipeline de Supabase lee el mismo objeto para contar altas/reactualizaciones.
    # Scrapy copia los settings por crawler (`Crawler.__init__`), pero
    # `ScrapeRunStats.__deepcopy__` conserva la identidad: las tres copias y el
    # pipeline real comparten este objeto, así el resumen refleja los conteos.
    settings.set("SCRAPE_RUN_STATS", stats, priority="cmdline")
    # Una sola carga de perfiles por run: los spiders reciben este resultado.
    profile_load = preload_profiles(settings)
    settings.set("SCRAPE_PROFILE_LOAD", profile_load, priority="cmdline")
    process = CrawlerProcess(settings)
    failed = []

    try:
        request_limit = int(os.getenv("REQUEST_BUDGET", str(DEFAULT_REQUEST_BUDGET)))
    except (TypeError, ValueError):
        logger.warning(
            "REQUEST_BUDGET inválido; se usa el default de %d", DEFAULT_REQUEST_BUDGET
        )
        request_limit = DEFAULT_REQUEST_BUDGET
    if request_limit <= 0:
        logger.warning("REQUEST_BUDGET debe ser positivo; se usa %d", DEFAULT_REQUEST_BUDGET)
        request_limit = DEFAULT_REQUEST_BUDGET

    budgets = allocate_budgets(request_limit, len(SPIDERS))
    logger.info(
        "Presupuesto total de peticiones: %d (%s)",
        request_limit,
        ", ".join(f"{name}={limit}" for (name, _), limit in zip(SPIDERS, budgets)),
    )
    if budgets and min(budgets) < MIN_BUDGET_PER_SPIDER:
        logger.warning(
            "Presupuesto bajo: cada spider necesita ~%d peticiones para cubrir "
            "5 búsquedas × 2 páginas. Considera subir REQUEST_BUDGET a %d.",
            MIN_BUDGET_PER_SPIDER,
            DEFAULT_REQUEST_BUDGET,
        )

    def crawl_from(index):
        if index >= len(SPIDERS):
            return None

        name, spider_cls = SPIDERS[index]
        deferred = process.crawl(
            spider_cls,
            budget=RequestBudget(budgets[index]),
            profile_load=profile_load,
        )

        def on_finished(result):
            if isinstance(result, Failure):
                failed.append(name)
                logger.error("Spider %r failed: %s", name, result.getTraceback())
            return crawl_from(index + 1)

        deferred.addBoth(on_finished)
        return deferred

    crawl_from(0)
    run_started_at = datetime.now(timezone.utc)
    # Starts the reactor and blocks until every chained crawl has finished.
    process.start()

    logger.info("Resultado del scrapeo: %s", stats.summary())

    try:
        notify_full_matches(
            settings.get("SUPABASE_URL"),
            settings.get("SUPABASE_SERVICE_ROLE_KEY"),
            run_started_at,
        )
    except Exception as exc:
        logger.error("Push notifications failed: %s", exc)

    if failed:
        print(f"Failed spiders: {', '.join(failed)}", file=sys.stderr)
        return 1

    try:
        min_new = int(os.getenv("MIN_NEW_VACANCIES", str(DEFAULT_MIN_NEW_VACANCIES)))
    except (TypeError, ValueError):
        min_new = DEFAULT_MIN_NEW_VACANCIES

    if stats.inserted < min_new:
        causes = stats.explain_zero_new(profile_load)
        logger.error(
            "Run terminó con %d vacantes nuevas (mínimo esperado: %d). "
            "Causas: %s. Resumen: %s",
            stats.inserted,
            min_new,
            "; ".join(causes),
            stats.summary(),
        )
        print(
            f"Sin vacantes nuevas: {stats.summary()}. Causas: {'; '.join(causes)}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
