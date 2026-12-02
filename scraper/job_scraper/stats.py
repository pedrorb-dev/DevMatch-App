"""Estadísticas compartidas de un run del scraper.

El pipeline de Supabase y ``run_spiders`` comparten una instancia de
``ScrapeRunStats`` a través de los settings de Scrapy. Así el run puede
distinguir entre vacantes nuevas y actualizaciones (un upsert 200 no implica
una inserción) y fallar cuando un día no se encontró nada nuevo.
"""


# Instancia de respaldo única por proceso. Solo se usa cuando un crawler no
# recibió ``SCRAPE_RUN_STATS`` (p. ej. ``scrapy crawl`` manual); nunca en el run
# diario, que siempre inyecta el objeto compartido.
_SHARED_FALLBACK = None


class ScrapeRunStats:
    def __init__(self):
        self.inserted = 0
        self.updated = 0
        self.failed_upserts = 0
        self.by_spider = {}
        # Evita contar dos veces la misma URL si aparece en búsquedas/páginas
        # distintas dentro del mismo run.
        self.seen_urls = set()

    def __deepcopy__(self, memo):
        """Mantiene la identidad al copiarse los settings de Scrapy.

        ``Crawler.__init__`` hace ``settings.copy()`` (un ``deepcopy``), así que
        sin esto cada crawler trabajaría con una copia de las estadísticas y
        ``run_spiders.main()`` leería siempre ceros. El run es la unidad de
        agregación: todas las copias deben ser el mismo objeto.
        """
        memo[id(self)] = self
        return self

    @classmethod
    def shared_fallback(cls):
        """Instancia de respaldo compartida por todos los crawlers del proceso."""
        global _SHARED_FALLBACK
        if _SHARED_FALLBACK is None:
            _SHARED_FALLBACK = cls()
        return _SHARED_FALLBACK

    @classmethod
    def reset_shared_fallback(cls):
        """Olvida la instancia de respaldo (solo para tests)."""
        global _SHARED_FALLBACK
        _SHARED_FALLBACK = None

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

    def explain_zero_new(self, profile_load=None):
        """Causas accionables cuando el run no alcanza el mínimo de nuevas.

        Distingue perfiles no cargados, spiders que no llegaron a producir
        upserts (0 URLs/vacantes), upserts fallidos y corridas donde todo fue
        actualización o duplicado. ``profile_load`` es duck-typed para no
        acoplar este módulo con ``query_builder``.
        """
        causes = []

        if profile_load is not None and not getattr(profile_load, "ok", True):
            status = getattr(profile_load, "status", "desconocido")
            detail = getattr(profile_load, "detail", "")
            cause = f"perfiles no cargados ({status}"
            cause += f": {detail})" if detail else ")"
            causes.append(cause)

        if not self.by_spider:
            causes.append(
                "0 URLs/vacantes: los spiders no llegaron a intentar ningún upsert "
                "(revisa perfiles, búsquedas, presupuesto y selectores)"
            )
            return causes

        if self.failed_upserts:
            causes.append(f"{self.failed_upserts} upserts fallidos")

        if self.updated and not self.inserted:
            duplicates = sum(
                bucket.get("duplicates_in_run", 0) for bucket in self.by_spider.values()
            )
            causes.append(
                f"{self.updated} upserts fueron actualizaciones o duplicados "
                f"({duplicates} repetidos dentro del run), ninguna vacante nueva"
            )

        if not causes:
            causes.append("no se alcanzó el mínimo esperado de vacantes nuevas")

        return causes

    def __repr__(self):
        return (
            f"ScrapeRunStats(inserted={self.inserted}, updated={self.updated}, "
            f"failed_upserts={self.failed_upserts})"
        )
