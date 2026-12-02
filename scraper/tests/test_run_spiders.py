import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from twisted.internet.defer import succeed

import run_spiders
from job_scraper.utils.query_builder import ProfileLoadResult


SCRAPER_DIR = Path(__file__).resolve().parents[1]


class FakeSettings:
    def __init__(self):
        self.values = {
            "SUPABASE_URL": "https://supabase.test",
            "SUPABASE_SERVICE_ROLE_KEY": "key",
        }

    def get(self, name, default=None):
        return self.values.get(name, default)

    def set(self, name, value, priority="project"):
        self.values[name] = value


class FakeCrawlerProcess:
    def __init__(self, settings, start_hooks):
        self.settings = settings
        self.start_hooks = start_hooks
        self.crawls = []

    def crawl(self, spider_cls, budget=None, **kwargs):
        self.crawls.append((spider_cls.name, budget, kwargs))
        # Deferred ya resuelto: encadena los spiders sin levantar el reactor.
        return succeed(None)

    def start(self):
        for hook in self.start_hooks:
            hook(self.settings)


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.delenv("REQUEST_BUDGET", raising=False)
    monkeypatch.delenv("MIN_NEW_VACANCIES", raising=False)
    monkeypatch.setattr(run_spiders, "get_project_settings", FakeSettings)

    settings_holder = []
    processes = []
    start_hooks = []
    profile_state = {
        "rows": [{"stack": ["Python", "Java"], "experiencia_anos": 2}],
        "calls": 0,
        "status": None,
        "detail": "",
    }

    def fake_load(**kwargs):
        profile_state["calls"] += 1
        if profile_state["status"]:
            return ProfileLoadResult(
                rows=[],
                status=profile_state["status"],
                detail=profile_state["detail"],
            )
        return ProfileLoadResult(
            rows=profile_state["rows"], status="injected", detail="carga de test"
        )

    def make_settings():
        settings = FakeSettings()
        settings_holder.append(settings)
        return settings

    def make_process(settings):
        process = FakeCrawlerProcess(settings, start_hooks)
        processes.append(process)
        return process

    monkeypatch.setattr(run_spiders, "get_project_settings", make_settings)
    monkeypatch.setattr(run_spiders, "CrawlerProcess", make_process)
    monkeypatch.setattr(run_spiders, "load_user_profiles", fake_load)
    monkeypatch.setattr(run_spiders, "notify_full_matches", lambda *args, **kwargs: 0)

    return settings_holder, processes, start_hooks, profile_state


def test_main_falla_sin_vacantes_nuevas(harness):
    settings_holder, processes, _, _ = harness

    assert run_spiders.main() == 1

    stats = settings_holder[0].get("SCRAPE_RUN_STATS")
    assert stats.inserted == 0
    assert [name for name, _, _ in processes[0].crawls] == [
        "hireline",
        "computrabajo",
        "getonbrd",
    ]
    assert sum(budget.limit for _, budget, _ in processes[0].crawls) == 120


def test_main_pasa_con_vacantes_nuevas(harness):
    settings_holder, _, start_hooks, _ = harness
    start_hooks.append(
        lambda settings: setattr(settings.get("SCRAPE_RUN_STATS"), "inserted", 2)
    )

    assert run_spiders.main() == 0

    assert settings_holder[0].get("SCRAPE_RUN_STATS").inserted == 2


def test_main_respeta_minimo_configurado(harness, monkeypatch):
    monkeypatch.setenv("MIN_NEW_VACANCIES", "2")
    _, _, start_hooks, _ = harness
    start_hooks.append(
        lambda settings: setattr(settings.get("SCRAPE_RUN_STATS"), "inserted", 1)
    )

    assert run_spiders.main() == 1


def test_main_precarga_perfiles_una_sola_vez_y_los_comparte(harness):
    settings_holder, processes, _, profile_state = harness

    run_spiders.main()

    assert profile_state["calls"] == 1
    shared = settings_holder[0].get("SCRAPE_PROFILE_LOAD")
    assert shared is not None
    assert all(kwargs["profile_load"] is shared for _, _, kwargs in processes[0].crawls)


def test_main_loguea_resumen_de_perfiles(harness, caplog):
    _, _, _, _ = harness

    with caplog.at_level(logging.INFO, logger="run_spiders"):
        run_spiders.main()

    messages = [record.getMessage() for record in caplog.records]
    assert any("Perfiles precargados para el run" in message for message in messages)
    assert any("tecnologías=2" in message for message in messages)
    assert any("niveles=[2]" in message for message in messages)


def test_main_loguea_error_cuando_la_carga_de_perfiles_falla(harness, caplog):
    _, processes, _, profile_state = harness
    profile_state["status"] = "no_credentials"
    profile_state["detail"] = "faltan SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY"

    with caplog.at_level(logging.ERROR, logger="run_spiders"):
        run_spiders.main()

    messages = [record.getMessage() for record in caplog.records]
    assert any("Perfiles NO precargados" in message for message in messages)
    assert any("no_credentials" in message for message in messages)
    shared = processes[0].crawls[0][2]["profile_load"]
    assert shared.status == "no_credentials"


# --- causa accionable de 0 nuevas (SPEC 13, paso 6) ------------------------


def _error_messages(caplog):
    return [record.getMessage() for record in caplog.records]


def test_main_falla_reporta_causa_perfiles_no_cargados(harness, caplog):
    _, _, _, profile_state = harness
    profile_state["status"] = "query_error"
    profile_state["detail"] = "boom"

    with caplog.at_level(logging.ERROR, logger="run_spiders"):
        assert run_spiders.main() == 1

    assert any(
        "perfiles no cargados (query_error: boom)" in message
        for message in _error_messages(caplog)
    )


def test_main_falla_reporta_causa_sin_urls(harness, caplog):
    with caplog.at_level(logging.ERROR, logger="run_spiders"):
        assert run_spiders.main() == 1

    assert any("0 URLs/vacantes" in message for message in _error_messages(caplog))


def test_main_falla_reporta_causa_duplicados(harness, caplog):
    _, _, start_hooks, _ = harness

    def solo_actualizaciones(settings):
        stats = settings.get("SCRAPE_RUN_STATS")
        stats.record("hireline", "https://example.test/1", is_new=False)

    start_hooks.append(solo_actualizaciones)

    with caplog.at_level(logging.ERROR, logger="run_spiders"):
        assert run_spiders.main() == 1

    assert any(
        "actualizaciones o duplicados" in message for message in _error_messages(caplog)
    )


def test_main_falla_reporta_causa_fallos_de_upsert(harness, caplog):
    _, _, start_hooks, _ = harness

    def con_fallo(settings):
        stats = settings.get("SCRAPE_RUN_STATS")
        stats.record("hireline", "https://example.test/1", is_new=False)
        stats.record_failure("computrabajo")

    start_hooks.append(con_fallo)

    with caplog.at_level(logging.ERROR, logger="run_spiders"):
        assert run_spiders.main() == 1

    assert any("1 upserts fallidos" in message for message in _error_messages(caplog))


# --- integración real de stats (SPEC 13, paso 5) ---------------------------


def _subprocess_env():
    """Entorno determinista: sin presupuesto/mínimo heredados de CI."""
    env = dict(os.environ)
    for name in ("REQUEST_BUDGET", "MIN_NEW_VACANCIES", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"):
        env.pop(name, None)
    return env


def test_integracion_real_los_conteos_llegan_al_stats_que_evalua_main():
    """Crawl real en subproceso: ``main()`` ve inserted/updated/failed_upserts.

    ``FakeCrawlerProcess`` no ejercita ``Crawler.__init__``, que copia los
    settings con un ``deepcopy``. Este test corre un ``CrawlerProcess`` real
    (spider y pipeline mínimos, sin red ni Supabase) y habría visto ceros con
    el bug anterior: el pipeline contabilizaba en una copia del stats.
    """
    completed = subprocess.run(
        [sys.executable, "-m", "tests._real_crawl_probe"],
        cwd=SCRAPER_DIR,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_subprocess_env(),
        timeout=120,
    )

    result_line = next(
        (line for line in completed.stdout.splitlines() if line.startswith("RESULT ")),
        None,
    )
    assert result_line is not None, (
        "el crawl real no reportó RESULT\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
    result = json.loads(result_line[len("RESULT ") :])

    assert completed.returncode == 0, completed.stderr
    assert result["exit_code"] == 0
    assert result["inserted"] == 2
    assert result["updated"] == 1
    assert result["failed_upserts"] == 1
    assert result["by_spider"]["mini"] == {
        "inserted": 2,
        "updated": 1,
        "failed_upserts": 1,
        "duplicates_in_run": 0,
    }
    # El pipeline contabilizó en el mismo objeto que main() evalúa, no en una
    # copia creada por Scrapy al copiar los settings por crawler.
    assert result["pipeline_stats_ids"] == [result["shared_stats_id"]]
    assert "nuevas=2" in result["summary"]
    assert "actualizadas=1" in result["summary"]
    assert "fallidas=1" in result["summary"]
