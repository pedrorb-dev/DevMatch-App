"""Tests de la causa accionable cuando el run no genera vacantes nuevas (SPEC 13)."""

from job_scraper.stats import ScrapeRunStats
from job_scraper.utils.query_builder import ProfileLoadResult


def _profile(status="ok", detail="1 perfiles cargados"):
    return ProfileLoadResult(
        rows=[{"stack": ["Python"], "experiencia_anos": 2}],
        status=status,
        detail=detail,
    )


def _joined(causes):
    return " | ".join(causes)


def test_sin_upserts_reporta_perfiles_no_cargados_y_cero_urls():
    causas = ScrapeRunStats().explain_zero_new(
        ProfileLoadResult(rows=[], status="no_credentials", detail="faltan keys")
    )

    texto = _joined(causas)
    assert "perfiles no cargados (no_credentials: faltan keys)" in texto
    assert "0 URLs/vacantes" in texto


def test_sin_upserts_con_perfiles_ok_reporta_cero_urls():
    causas = ScrapeRunStats().explain_zero_new(_profile())

    assert len(causas) == 1
    assert "0 URLs/vacantes" in causas[0]
    assert "perfiles no cargados" not in causas[0]


def test_todo_actualizado_reporta_actualizaciones_y_duplicados():
    stats = ScrapeRunStats()
    stats.record("hireline", "https://example.test/1", is_new=False)
    stats.record("hireline", "https://example.test/2", is_new=False)

    texto = _joined(stats.explain_zero_new(_profile()))

    assert "2 upserts fueron actualizaciones o duplicados" in texto
    assert "(0 repetidos dentro del run)" in texto
    assert "ninguna vacante nueva" in texto


def test_duplicados_dentro_del_run_se_contabilizan():
    stats = ScrapeRunStats()
    stats.record("hireline", "https://example.test/1", is_new=False)
    stats.record("hireline", "https://example.test/1", is_new=False)

    texto = _joined(stats.explain_zero_new(_profile()))

    assert "2 upserts fueron actualizaciones o duplicados" in texto
    assert "(1 repetidos dentro del run)" in texto


def test_fallos_de_upsert_se_reportan_como_causa():
    stats = ScrapeRunStats()
    stats.record("hireline", "https://example.test/1", is_new=False)
    stats.record_failure("computrabajo")

    texto = _joined(stats.explain_zero_new(_profile()))

    assert "1 upserts fallidos" in texto
    assert "actualizaciones o duplicados" in texto


def test_multiples_causas_se_acumulan():
    stats = ScrapeRunStats()
    stats.record("hireline", "https://example.test/1", is_new=False)
    stats.record_failure("computrabajo")

    causas = stats.explain_zero_new(
        ProfileLoadResult(rows=[], status="query_error", detail="boom")
    )

    texto = _joined(causas)
    assert "perfiles no cargados (query_error: boom)" in texto
    assert "1 upserts fallidos" in texto
    assert "actualizaciones o duplicados" in texto
