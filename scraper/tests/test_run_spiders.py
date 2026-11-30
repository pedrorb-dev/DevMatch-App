import pytest
from twisted.internet.defer import succeed

import run_spiders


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
        self.crawls.append((spider_cls.name, budget))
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
    monkeypatch.setattr(run_spiders, "notify_full_matches", lambda *args, **kwargs: 0)

    return settings_holder, processes, start_hooks


def test_main_falla_sin_vacantes_nuevas(harness):
    settings_holder, processes, _ = harness

    assert run_spiders.main() == 1

    stats = settings_holder[0].get("SCRAPE_RUN_STATS")
    assert stats.inserted == 0
    assert [name for name, _ in processes[0].crawls] == [
        "hireline",
        "computrabajo",
        "getonbrd",
    ]
    assert sum(budget.limit for _, budget in processes[0].crawls) == 120


def test_main_pasa_con_vacantes_nuevas(harness):
    settings_holder, _, start_hooks = harness
    start_hooks.append(
        lambda settings: setattr(settings.get("SCRAPE_RUN_STATS"), "inserted", 2)
    )

    assert run_spiders.main() == 0

    assert settings_holder[0].get("SCRAPE_RUN_STATS").inserted == 2


def test_main_respeta_minimo_configurado(harness, monkeypatch):
    monkeypatch.setenv("MIN_NEW_VACANCIES", "2")
    _, _, start_hooks = harness
    start_hooks.append(
        lambda settings: setattr(settings.get("SCRAPE_RUN_STATS"), "inserted", 1)
    )

    assert run_spiders.main() == 1
