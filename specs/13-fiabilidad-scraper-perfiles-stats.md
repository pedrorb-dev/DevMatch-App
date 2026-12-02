# SPEC 13 — Fiabilidad del scraper: carga de perfiles y estadísticas reales

> **Estado:** Aprobado
> **Depende de:** SPEC 05, SPEC 06, SPEC 07, SPEC 12
> **Fecha:** 2026-12-01
> **Objetivo:** Hacer fiable el run diario del scraper precargando `user_profiles` con errores visibles, compartiendo una sola instancia de estadísticas entre pipelines y run, y reportando causas claras cuando no se generan vacantes nuevas.

## Scope

**Incluido:**

- Precargar `user_profiles` una vez en `scraper/run_spiders.py` antes de iniciar los crawls, con logging explícito del resultado (perfiles cargados, stack total, niveles activos) o del error.
- Pasar las filas precargadas de perfiles al builder/spiders para que `SearchQueryBuilder` no dependa de consultas repetidas por spider durante el run.
- Eliminar el fallback silencioso de `scraper/job_scraper/utils/query_builder.py:_fetch_user_profiles()`; ante falta de credenciales, error de consulta o 0 perfiles, loguear la causa con detalle y devolver el resultado vacío solo de forma explícita.
- Hacer determinista la propagación de `ScrapeRunStats` en `scraper/job_scraper/pipelines.py` y `scraper/run_spiders.py`: el pipeline no debe crear una instancia nueva silenciosamente cuando falta el stats compartido; debe loguear warning fuerte y usar un mecanismo compartido determinista.
- Agregar test de integración real que verifique que los conteos registrados por el pipeline se reflejan en el `ScrapeRunStats` que evalúa `main()` en `run_spiders.py`.
- Distinguir en logs/resumen la causa de 0 nuevas: perfiles no cargados, 0 URLs generadas, todos los upserts duplicados/actualizados, o fallos de upsert.
- GetOnBrd: si la causa es perfiles no cargados, tratarlo como condición visible y no como crawl silencioso normal; si realmente hay 0 perfiles/stack configurado, emitir warning explícito con el motivo y conservar 0 URLs, dejando la causa en el resumen.
- Conservar la guarda `MIN_NEW_VACANCIES` con default `1` y exit code `1` cuando no se alcance el mínimo, pero con mensaje accionable.

**Fuera de alcance (specs futuras):**

- Rotación de credenciales/secretos comprometidos (operación fuera del repo).
- Cambios de esquema en Supabase (`last_seen_at`, `updated_at`, migraciones de tablas).
- Nuevas fuentes de scraping o cambios en selectores HTML de Hireline/Computrabajo/GetOnBrd.
- Ajustar el algoritmo de match, enrichment o filtros TI existentes.
- Backfill o truncado de datos en Supabase.
- Cambiar la política de `ROBOTSTXT_OBEY`, delays, concurrencia o presupuesto por defecto, salvo logs/diagnóstico necesarios.

## Data model

Esta spec no introduce tablas ni columnas nuevas. Reutiliza el modelo existente de `user_profiles`, `vacantes` y el objeto en memoria `ScrapeRunStats`.

Estructuras en memoria relevantes:

```py
# scraper/job_scraper/stats.py
class ScrapeRunStats:
    inserted: int
    updated: int
    failed_upserts: int
    by_spider: dict[str, dict[str, int]]
    seen_urls: set[str]
```

```py
# Forma esperada de filas precargadas desde user_profiles
ProfileRow = {
    "stack": list[str] | str | None,
    "experiencia_anos": int | None,
}
```

Convenciones:

- `SearchQueryBuilder` debe poder construirse con filas precargadas (`rows=`/equivalente) o cargarlas explícitamente; en el run diario se prefiere la ruta precargada.
- `ScrapeRunStats` es la única fuente de verdad del resumen del run. Ningún pipeline debe contabilizar en una instancia distinta sin advertencia visible.
- Los logs de causa usan texto claro y estable; no dependen de parseo frágil por tests salvo para mensajes clave explícitamente cubiertos.

## Implementation plan

1. **Exponer carga explícita de perfiles.** En `scraper/job_scraper/utils/query_builder.py`, extraer/ajustar la carga de perfiles para que distinga `sin credenciales`, `error de consulta` y `0 perfiles`. Reemplazar el `except Exception: return []` silencioso por log con excepción/contexto. Mantener el comportamiento fail-safe de no inventar perfiles, pero nunca silencioso. Verificar con `pytest scraper/tests/test_query_builder.py`.
2. **Precargar perfiles en el run.** En `scraper/run_spiders.py`, cargar `user_profiles` una sola vez antes de `crawl_from(0)`. Loguear cantidad de perfiles, tecnologías únicas y niveles activos. Si la carga falla, registrar la causa y propagar un estado explícito que impida tratar GetOnBrd como “sin stack normal”. Verificar con tests de `run_spiders`.
3. **Inyectar perfiles en spiders/builders.** Ajustar `scraper/job_scraper/spiders/hireline_spider.py`, `scraper/job_scraper/spiders/computrabajo_spider.py` y `scraper/job_scraper/spiders/getonbrd_spider.py` para aceptar filas precargadas o un builder ya configurado. Evitar consultas repetidas por spider. Verificar con tests de spiders existentes/ajustados.
4. **Hacer determinista `ScrapeRunStats`.** En `scraper/job_scraper/pipelines.py`, eliminar la creación silenciosa de stats alterno en `from_crawler` cuando no se encuentra el compartido; emitir warning fuerte con el nombre del spider/crawler y usar un mecanismo determinista compartido. En `scraper/run_spiders.py`, garantizar que el mismo objeto llegue al pipeline real de Scrapy. Verificar con test unitario de pipeline.
5. **Agregar integración real de stats.** Crear/ajustar un test que ejecute un crawl real mínimo (spider/pipeline de prueba bajo `scraper/tests/`) y confirme que `run_spiders.main()`/el objeto stats compartido recibe `inserted/updated/failed_upserts`. Este test debe cubrir el caso que hoy no cubre `FakeCrawlerProcess`. Verificar con `pytest scraper/tests/test_run_spiders.py -q`.
6. **Mejorar resumen y causa de 0 nuevas.** En `scraper/job_scraper/stats.py` y/o `scraper/run_spiders.py`, incluir en el resumen/log información suficiente para distinguir perfiles no cargados, 0 URLs, todos duplicados y fallos de upsert. Conservar `MIN_NEW_VACANCIES` default `1` y exit code `1`. Verificar con tests.
7. **Endurecer GetOnBrd ante falta de perfiles.** En `scraper/job_scraper/spiders/getonbrd_spider.py`, si no hay URLs por falta de carga de perfiles, emitir warning/error visible con causa; si hay 0 perfiles/stack reales, warning explícito distinto. No agregar rutas genéricas inventadas en esta spec. Verificar con test del spider.
8. **Verificación final.** Ejecutar `cd scraper && python -m pytest -q`. Dejar el cambio listo para un `workflow_dispatch` de `Daily Job Scrape`, donde el log debe mostrar carga de perfiles, URLs por spider coherentes, y resumen final coherente con los conteos de Scrapy.

## Acceptance criteria

- [ ] `python -m pytest -q` dentro de `scraper/` termina en verde.
- [ ] `SearchQueryBuilder` no traga excepciones de carga de `user_profiles`; los logs distinguen sin credenciales, error de consulta y 0 perfiles.
- [ ] `run_spiders.py` precarga `user_profiles` una sola vez por run y registra el resultado antes de crawlear.
- [ ] Hireline, Computrabajo y GetOnBrd usan la misma información de perfiles precargada durante el run, sin depender de consultas silenciosas repetidas por spider.
- [ ] `SupabaseUpsertPipeline` no crea una instancia alterna de `ScrapeRunStats` sin warning fuerte; el resumen final de `run_spiders.py` refleja los conteos reales de upsert.
- [ ] Existe un test de integración real que falla con el comportamiento anterior y pasa con el fix de propagación de stats.
- [ ] Cuando `inserted < MIN_NEW_VACANCIES`, el run sale con código 1 y el log incluye una causa accionable (perfiles no cargados, 0 URLs, duplicados/actualizados, o fallos de upsert).
- [ ] GetOnBrd no reporta 0 URLs como caso ambiguo: el log distingue falta de perfiles por error de carga vs ausencia real de stack/perfiles.
- [ ] No se modifican esquemas de Supabase ni el comportamiento del enrichment/match existente fuera de la observabilidad y la inyección de perfiles/stats.

## Decisions

- **Sí:** precargar perfiles una vez en `run_spiders.py` e inyectarlos. **No:** seguir consultando Supabase por cada builder/spider con fallos silenciosos.
- **Sí:** loguear excepciones y causas de carga de perfiles. **No:** `except Exception: return []`.
- **Sí:** hacer determinista el stats compartido y agregar integración real. **No:** confiar solo en tests con `CrawlerProcess` mockeado.
- **Sí:** conservar `MIN_NEW_VACANCIES=1` y exit code 1. **No:** ocultar runs sin vacantes nuevas.
- **Sí:** diferenciar causa de 0 URLs en GetOnBrd. **No:** agregar rutas genéricas inventadas sin validar cobertura.
- **No:** cambiar esquema Supabase, rotar credenciales desde código o tocar el filtro TI/enrichment en esta spec.

## Risks

| Riesgo | Mitigación |
| --- | --- |
| Cambiar la firma/inyección de perfiles rompe spiders o tests existentes | Mantener compatibilidad con constructor actual (`from_settings`/`rows`) y actualizar tests afectados en el mismo paso. |
| La integración real con Scrapy/Twisted sea frágil en CI | Usar spider/pipeline mínimos en memoria, sin red ni Supabase real; aislar el reactor/proceso en el test. |
| El mecanismo de stats compartido dependa de un detalle interno de Scrapy | Cubrirlo con integración real y warning fuerte ante fallback; evitar fallback silencioso. |
| Se confunda “0 perfiles reales” con “falló la carga” | Registrar estados distintos en logs y en el resumen/causa final. |
| El run siga fallando por falta real de vacantes nuevas tras el fix | La guarda seguirá activa, pero el log indicará si hubo perfiles, URLs, duplicados o fallos, permitiendo diagnóstico rápido. |

## Qué **no** está en esta spec

- Rotación de secretos/PATs/Supabase keys.
- Truncado o limpieza de datos en Supabase.
- Cambios de esquema o migraciones SQL.
- Nuevos portales, selectores o reglas de extracción.
- Cambios en matching, enrichment, geocoding o notificaciones.

Cada uno de esos, si llega, va en su propia spec.