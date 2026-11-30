"""Estadísticas compartidas de un run del scraper.

El pipeline de Supabase y ``run_spiders`` comparten una instancia de
``ScrapeRunStats`` a través de los settings de Scrapy. Así el run puede
distinguir entre vacantes nuevas y actualizaciones (un upsert 200 no implica
una inserción) y fallar cuando un día no se encontró nada nuevo.
"""


class ScrapeRunStats:
    def __init__(self):
        self.inserted = 0
        self.updated = 0
        self.failed_upserts = 0
        self.by_spider = {}
        # Evita contar dos veces la misma URL si aparece en búsquedas/páginas
        # distintas dentro del mismo run.
        self.seen_urls = set()

    def record(self, spider_name, url, *, is_new):
        """Registra el resultado de un upsert already-known/new para ``url``.

        ``is_new`` se calcula antes del upsert consultando si la URL ya existe
        en Supabase. Si la URL ya fue vista en este run, se contabiliza como
        duplicado interno y no como una vacante nueva adicional.
        """
        name = spider_name or "unknown"
        bucket = self.by_spider.setdefault(
            name, {"inserted": 0, "updated": 0, "failed_upserts": 0, "duplicates_in_run": 0}
        )

        if url and url in self.seen_urls:
            bucket["duplicates_in_run"] += 1
            self.updated += 1
            bucket["updated"] += 1
            return

        if url:
            self.seen_urls.add(url)

        if is_new:
            self.inserted += 1
            bucket["inserted"] += 1
        else:
            self.updated += 1
            bucket["updated"] += 1

    def record_failure(self, spider_name):
        name = spider_name or "unknown"
        self.failed_upserts += 1
        bucket = self.by_spider.setdefault(
            name, {"inserted": 0, "updated": 0, "failed_upserts": 0, "duplicates_in_run": 0}
        )
        bucket["failed_upserts"] += 1

    def summary(self):
        parts = [f"nuevas={self.inserted}", f"actualizadas={self.updated}"]
        if self.failed_upserts:
            parts.append(f"fallidas={self.failed_upserts}")
        for name in sorted(self.by_spider):
            bucket = self.by_spider[name]
            parts.append(
                f"{name}: nuevas={bucket['inserted']}, actualizadas={bucket['updated']}"
            )
        return ", ".join(parts)

    def __repr__(self):
        return (
            f"ScrapeRunStats(inserted={self.inserted}, updated={self.updated}, "
            f"failed_upserts={self.failed_upserts})"
        )
