from datetime import date
import logging
from types import SimpleNamespace

import pytest

from job_scraper.utils import query_builder
from job_scraper.utils.query_builder import (
    SearchQueryBuilder,
    current_rotation_day,
    rotate_url_window,
    should_follow_job,
)


def make_builder(rows):
    return SearchQueryBuilder(rows=rows)


# --- generación de URLs ----------------------------------------------------


def test_build_urls_hireline_perfil_cero_anos():
    builder = make_builder([{"stack": ["Java", "Python"], "experiencia_anos": 0}])

    assert builder.build_urls("hireline") == [
        "https://hireline.io/mx/empleos-de-trainee",
        "https://hireline.io/mx/empleos-de-becario-ti",
        "https://hireline.io/mx/empleos?k=Java",
        "https://hireline.io/mx/empleos?k=Python",
    ]


def test_build_urls_occ_perfil_cero_anos():
    builder = make_builder([{"stack": ["Java", "Python"], "experiencia_anos": 0}])

    assert builder.build_urls("occ") == [
        "https://www.occ.com.mx/empleos/de-practicante/",
        "https://www.occ.com.mx/empleos/de-java/",
        "https://www.occ.com.mx/empleos/de-python/",
    ]


def test_build_urls_hireline_perfil_dos_anos():
    builder = make_builder([{"stack": ["Java", "Python"], "experiencia_anos": 2}])

    assert builder.build_urls("hireline") == [
        "https://hireline.io/mx/empleos-de-desarrollador-junior",
        "https://hireline.io/mx/empleos?k=Java",
        "https://hireline.io/mx/empleos?k=Python",
    ]


def test_build_urls_occ_perfil_dos_anos():
    builder = make_builder([{"stack": ["Java", "Python"], "experiencia_anos": 2}])

    # Sin perfiles de 0 años no se busca la ruta de practicante.
    assert builder.build_urls("occ") == [
        "https://www.occ.com.mx/empleos/de-java/",
        "https://www.occ.com.mx/empleos/de-python/",
    ]


def test_build_urls_hireline_perfil_cinco_anos():
    builder = make_builder([{"stack": ["Java", "Python"], "experiencia_anos": 5}])

    assert builder.build_urls("hireline") == [
        "https://hireline.io/mx/empleos-de-senior",
        "https://hireline.io/mx/empleos?k=Java",
        "https://hireline.io/mx/empleos?k=Python",
    ]


def test_build_urls_occ_perfil_cinco_anos():
    builder = make_builder([{"stack": ["Java", "Python"], "experiencia_anos": 5}])

    assert builder.build_urls("occ") == [
        "https://www.occ.com.mx/empleos/de-java/",
        "https://www.occ.com.mx/empleos/de-python/",
    ]


def test_build_urls_computrabajo_perfil_cero_anos():
    builder = make_builder([{"stack": ["Java", "Python"], "experiencia_anos": 0}])

    assert builder.build_urls("computrabajo") == [
        "https://mx.computrabajo.com/trabajo-de-trainee-ti",
        "https://mx.computrabajo.com/trabajo-de-java",
        "https://mx.computrabajo.com/trabajo-de-practicante-java",
        "https://mx.computrabajo.com/trabajo-de-becario-java",
        "https://mx.computrabajo.com/trabajo-de-desarrollador-junior-java",
        "https://mx.computrabajo.com/trabajo-de-python",
        "https://mx.computrabajo.com/trabajo-de-practicante-python",
        "https://mx.computrabajo.com/trabajo-de-becario-python",
        "https://mx.computrabajo.com/trabajo-de-desarrollador-junior-python",
    ]


def test_build_urls_computrabajo_perfil_dos_anos():
    builder = make_builder([{"stack": ["Java", "Python"], "experiencia_anos": 2}])

    assert builder.build_urls("computrabajo") == [
        "https://mx.computrabajo.com/trabajo-de-java",
        "https://mx.computrabajo.com/trabajo-de-desarrollador-java",
        "https://mx.computrabajo.com/trabajo-de-python",
        "https://mx.computrabajo.com/trabajo-de-desarrollador-python",
    ]


def test_build_urls_computrabajo_perfil_cinco_anos():
    builder = make_builder([{"stack": ["Java", "Python"], "experiencia_anos": 5}])

    assert builder.build_urls("computrabajo") == [
        "https://mx.computrabajo.com/trabajo-de-java",
        "https://mx.computrabajo.com/trabajo-de-senior-java",
        "https://mx.computrabajo.com/trabajo-de-lider-tecnico-java",
        "https://mx.computrabajo.com/trabajo-de-python",
        "https://mx.computrabajo.com/trabajo-de-senior-python",
        "https://mx.computrabajo.com/trabajo-de-lider-tecnico-python",
    ]


def test_build_urls_computrabajo_sin_perfiles_solo_ruta_de_entrada():
    builder = make_builder([])

    assert builder.build_urls("computrabajo") == [
        "https://mx.computrabajo.com/trabajo-de-trainee-ti",
    ]


def test_build_urls_computrabajo_combina_rangos_y_dedupea_stack():
    builder = make_builder(
        [
            {"stack": ["Java"], "experiencia_anos": 0},
            {"stack": ["Java", "SQL"], "experiencia_anos": 2},
            {"stack": ["Java", "SQL"], "experiencia_anos": 5},
        ]
    )

    urls = builder.build_urls("computrabajo")

    assert urls[0] == "https://mx.computrabajo.com/trabajo-de-trainee-ti"
    assert urls.count("https://mx.computrabajo.com/trabajo-de-java") == 1
    assert "https://mx.computrabajo.com/trabajo-de-practicante-java" in urls
    assert "https://mx.computrabajo.com/trabajo-de-desarrollador-java" in urls
    assert "https://mx.computrabajo.com/trabajo-de-senior-java" in urls
    assert "https://mx.computrabajo.com/trabajo-de-lider-tecnico-java" in urls


def test_build_urls_combina_todos_los_perfiles():
    builder = make_builder(
        [
            {"stack": ["Java"], "experiencia_anos": 0},
            {"stack": ["Python"], "experiencia_anos": 2},
            {"stack": ["Java", "SQL"], "experiencia_anos": 5},
        ]
    )

    hireline_urls = builder.build_urls("hireline")
    assert "https://hireline.io/mx/empleos-de-trainee" in hireline_urls
    assert "https://hireline.io/mx/empleos-de-becario-ti" in hireline_urls
    assert "https://hireline.io/mx/empleos-de-desarrollador-junior" in hireline_urls
    assert "https://hireline.io/mx/empleos-de-senior" in hireline_urls
    assert "https://hireline.io/mx/empleos?k=Java" in hireline_urls
    assert "https://hireline.io/mx/empleos?k=Python" in hireline_urls
    assert "https://hireline.io/mx/empleos?k=SQL" in hireline_urls
    # stack único, sin repetir la tecnología compartida
    assert hireline_urls.count("https://hireline.io/mx/empleos?k=Java") == 1

    occ_urls = builder.build_urls("occ")
    assert "https://www.occ.com.mx/empleos/de-practicante/" in occ_urls
    assert occ_urls.count("https://www.occ.com.mx/empleos/de-java/") == 1


def test_build_urls_sin_perfiles_usa_rutas_de_entrada():
    builder = make_builder([])

    assert builder.build_urls("hireline") == [
        "https://hireline.io/mx/empleos-de-trainee",
        "https://hireline.io/mx/empleos-de-becario-ti",
    ]
    assert builder.build_urls("occ") == [
        "https://www.occ.com.mx/empleos/de-practicante/",
    ]


def test_build_urls_sin_stack_no_genera_busquedas_de_tecnologia():
    builder = make_builder([{"stack": [], "experiencia_anos": 2}])

    assert builder.build_urls("hireline") == [
        "https://hireline.io/mx/empleos-de-trainee",
        "https://hireline.io/mx/empleos-de-becario-ti",
        "https://hireline.io/mx/empleos-de-desarrollador-junior",
    ]
    assert builder.build_urls("occ") == [
        "https://www.occ.com.mx/empleos/de-practicante/",
    ]


def test_build_urls_acepta_stack_como_string():
    builder = make_builder([{"stack": "Spring Boot", "experiencia_anos": 2}])

    assert builder.build_urls("hireline") == [
        "https://hireline.io/mx/empleos-de-desarrollador-junior",
        "https://hireline.io/mx/empleos?k=Spring+Boot",
    ]
    assert builder.build_urls("occ") == [
        "https://www.occ.com.mx/empleos/de-spring-boot/",
    ]


@pytest.mark.parametrize(
    ("stack", "occ_url"),
    [
        ("C#", "https://www.occ.com.mx/empleos/de-c-sharp/"),
        (".NET", "https://www.occ.com.mx/empleos/de-dotnet/"),
        ("Node.js", "https://www.occ.com.mx/empleos/de-node-js/"),
        ("React", "https://www.occ.com.mx/empleos/de-react/"),
        ("Rust", "https://www.occ.com.mx/empleos/de-rust/"),
        ("Ruby on Rails", "https://www.occ.com.mx/empleos/de-ruby-on-rails/"),
    ],
)
def test_build_urls_occ_slugs(stack, occ_url):
    builder = make_builder([{"stack": [stack], "experiencia_anos": 2}])

    assert occ_url in builder.build_urls("occ")


# --- Get on Board -----------------------------------------------------------


@pytest.mark.parametrize("experiencia_anos", [0, 2, 5])
def test_build_urls_getonbrd_mismas_urls_por_tecnologia_sin_importar_anos(experiencia_anos):
    builder = make_builder([{"stack": ["Java", "Python"], "experiencia_anos": experiencia_anos}])

    # Sin rutas de seniority: el mismo conjunto para 0, 2 y 5 años.
    assert builder.build_urls("getonbrd") == [
        "https://www.getonbrd.com/jobs-java",
        "https://www.getonbrd.com/jobs-python",
    ]


def test_build_urls_getonbrd_dedupea_stack_entre_perfiles():
    builder = make_builder(
        [
            {"stack": ["Java"], "experiencia_anos": 0},
            {"stack": ["Java", "Python"], "experiencia_anos": 2},
            {"stack": ["Java", "Python"], "experiencia_anos": 5},
        ]
    )

    assert builder.build_urls("getonbrd") == [
        "https://www.getonbrd.com/jobs-java",
        "https://www.getonbrd.com/jobs-python",
    ]


def test_build_urls_getonbrd_stack_vacio_no_genera_urls():
    builder = make_builder([{"stack": [], "experiencia_anos": 2}])

    assert builder.build_urls("getonbrd") == []


def test_build_urls_getonbrd_sin_perfiles_no_genera_urls():
    builder = make_builder([])

    assert builder.build_urls("getonbrd") == []


@pytest.mark.parametrize(
    ("stack", "getonbrd_url"),
    [
        ("C#", "https://www.getonbrd.com/jobs-c-sharp"),
        (".NET", "https://www.getonbrd.com/jobs-dotnet"),
        ("Node.js", "https://www.getonbrd.com/jobs-node-js"),
        ("Spring Boot", "https://www.getonbrd.com/jobs-spring-boot"),
        ("React", "https://www.getonbrd.com/jobs-react"),
        ("Ruby on Rails", "https://www.getonbrd.com/jobs-ruby-on-rails"),
        # Fallback `_slugify` para tecnologías fuera del mapa canónico.
        ("Rust", "https://www.getonbrd.com/jobs-rust"),
        ("Google Cloud", "https://www.getonbrd.com/jobs-google-cloud"),
    ],
)
def test_build_urls_getonbrd_slugs(stack, getonbrd_url):
    builder = make_builder([{"stack": [stack], "experiencia_anos": 2}])

    assert getonbrd_url in builder.build_urls("getonbrd")


def test_build_urls_getonbrd_acepta_stack_como_string():
    builder = make_builder([{"stack": "Spring Boot", "experiencia_anos": 2}])

    assert builder.build_urls("getonbrd") == [
        "https://www.getonbrd.com/jobs-spring-boot",
    ]


def test_build_urls_rechaza_plataforma_desconocida():
    builder = make_builder([{"stack": ["Java"], "experiencia_anos": 2}])

    with pytest.raises(ValueError):
        builder.build_urls("linkedin")


def test_build_urls_menciona_getonbrd_en_el_error():
    builder = make_builder([{"stack": ["Java"], "experiencia_anos": 2}])

    with pytest.raises(ValueError, match="getonbrd"):
        builder.build_urls("linkedin")


def test_build_urls_menciona_computrabajo_en_el_error():
    builder = make_builder([{"stack": ["Java"], "experiencia_anos": 2}])

    with pytest.raises(ValueError, match="computrabajo"):
        builder.build_urls("linkedin")


@pytest.mark.parametrize(
    ("stack", "computrabajo_url"),
    [
        ("C#", "https://mx.computrabajo.com/trabajo-de-c-sharp"),
        (".NET", "https://mx.computrabajo.com/trabajo-de-dotnet"),
        ("Node.js", "https://mx.computrabajo.com/trabajo-de-node-js"),
        ("React", "https://mx.computrabajo.com/trabajo-de-react"),
        ("Ruby on Rails", "https://mx.computrabajo.com/trabajo-de-ruby-on-rails"),
        # Fallback `_slugify` para tecnologías fuera del mapa canónico.
        ("Rust", "https://mx.computrabajo.com/trabajo-de-rust"),
    ],
)
def test_build_urls_computrabajo_slugs(stack, computrabajo_url):
    builder = make_builder([{"stack": [stack], "experiencia_anos": 2}])

    assert computrabajo_url in builder.build_urls("computrabajo")


def test_perfil_se_cachea_entre_llamadas():
    rows = [{"stack": ["Java"], "experiencia_anos": 2}]
    builder = make_builder(rows)

    first = builder.build_urls("hireline")
    rows.append({"stack": ["Python"], "experiencia_anos": 2})

    assert builder.build_urls("hireline") == first


# --- should_follow_job -----------------------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "Becario de TI",
        "Becaria de desarrollo",
        "Practicante de desarrollo",
        "Estadías en TI",
        "Estadias en TI",
        "Software Engineer Intern",
        "Trainee Developer",
        "Desarrollador sin experiencia",
        "Developer (no experience required)",
    ],
)
def test_should_follow_job_descarta_entrada_sin_perfiles_de_cero(title):
    assert should_follow_job(title, [2]) is False
    assert should_follow_job(title, [5]) is False


@pytest.mark.parametrize(
    "title",
    [
        "Senior Java Developer",
        "Sr. Backend Developer",
        "Lead Software Engineer",
        "Software Architect",
        "Engineering Manager",
    ],
)
def test_should_follow_job_descarta_senior_sin_perfiles_senior(title):
    assert should_follow_job(title, [0]) is False
    assert should_follow_job(title, [2]) is False


@pytest.mark.parametrize(
    "title",
    ["Desarrollador Java", "Analista de datos", "Frontend Developer"],
)
def test_should_follow_job_acepta_titulos_neutros(title):
    assert should_follow_job(title, [0]) is True
    assert should_follow_job(title, [2]) is True
    assert should_follow_job(title, [5]) is True


def test_should_follow_job_acepta_entrada_y_senior_cuando_hay_perfiles():
    assert should_follow_job("Becario de TI", [0, 2]) is True
    assert should_follow_job("Senior Java Developer", [2, 5]) is True
    assert should_follow_job("Practicante de desarrollo", [0]) is True
    assert should_follow_job("Software Architect", [5]) is True


def test_should_follow_job_sin_perfiles_no_descarta_nada():
    assert should_follow_job("Becario de TI", []) is True
    assert should_follow_job("Senior Java Developer", []) is True
    assert should_follow_job("Trainee Developer", None) is True


def test_should_follow_job_titulo_vacio_no_descarta():
    assert should_follow_job("", [2]) is True
    assert should_follow_job(None, [2]) is True


def test_query_builder_delega_should_follow_job():
    builder = make_builder([{"stack": ["Java"], "experiencia_anos": 2}])

    assert builder.should_follow_job("Desarrollador Java") is True
    assert builder.should_follow_job("Becario de TI") is False
    assert builder.should_follow_job("Senior Java Developer") is False


# --- slugs derivados del catálogo (SPEC 12) ---------------------------------


def test_no_quedan_diccionarios_de_slugs_duplicados():
    for name in ("OCC_STACK_SLUGS", "COMPUTRABAJO_STACK_SLUGS", "GETONBRD_STACK_SLUGS"):
        assert not hasattr(query_builder, name)


@pytest.mark.parametrize(
    ("stack", "slug"),
    [
        ("React Native", "react-native"),
        ("Next.js", "next-js"),
        ("NestJS", "nestjs"),
        ("FastAPI", "fastapi"),
        ("Terraform", "terraform"),
        ("Kafka", "kafka"),
        ("Elasticsearch", "elasticsearch"),
    ],
)
def test_slugs_de_stacks_nuevos_salen_del_catalogo(stack, slug):
    builder = make_builder([{"stack": [stack], "experiencia_anos": 2}])

    assert f"https://www.occ.com.mx/empleos/de-{slug}/" in builder.build_urls("occ")
    assert f"https://mx.computrabajo.com/trabajo-de-{slug}" in builder.build_urls("computrabajo")
    assert f"https://www.getonbrd.com/jobs-{slug}" in builder.build_urls("getonbrd")


def test_slug_desconocido_usa_slugify_como_fallback():
    builder = make_builder([{"stack": ["Haskell"], "experiencia_anos": 2}])

    assert "https://www.occ.com.mx/empleos/de-haskell/" in builder.build_urls("occ")
    assert "https://mx.computrabajo.com/trabajo-de-haskell" in builder.build_urls("computrabajo")
    assert "https://www.getonbrd.com/jobs-haskell" in builder.build_urls("getonbrd")


# --- rotación diaria de búsquedas -------------------------------------------


def test_rotate_url_window_cambia_la_ventana_segun_el_dia():
    urls = [f"https://example.com/q/{index}" for index in range(12)]

    assert rotate_url_window(urls, 5, day=0) == urls[:5]
    assert rotate_url_window(urls, 5, day=1) == urls[5:10]
    assert rotate_url_window(urls, 5, day=2) == [urls[10], urls[11], urls[0], urls[1], urls[2]]


def test_rotate_url_window_no_repite_urls_al_envolver():
    urls = [f"u{index}" for index in range(12)]

    assert len(set(rotate_url_window(urls, 5, day=2))) == 5


def test_rotate_url_window_respeta_lista_corta_y_limite_cero():
    assert rotate_url_window(["a", "b"], 5, day=7) == ["a", "b"]
    assert rotate_url_window(["a", "b"], 0, day=7) == []


def test_current_rotation_day_acepta_scrape_day(monkeypatch):
    monkeypatch.setenv("SCRAPE_DAY", "2026-11-29")

    assert current_rotation_day() == date(2026, 11, 29).toordinal()


# --- carga explícita de perfiles (SPEC 13) ---------------------------------


class _FakeQuery:
    def __init__(self, data=None, error=None):
        self._data = data
        self._error = error

    def select(self, *_args, **_kwargs):
        return self

    def execute(self):
        if self._error is not None:
            raise self._error
        return SimpleNamespace(data=self._data)


class _FakeClient:
    def __init__(self, data=None, error=None):
        self._data = data
        self._error = error
        self.queried_tables = []

    def table(self, name):
        self.queried_tables.append(name)
        return _FakeQuery(data=self._data, error=self._error)


def test_load_user_profiles_sin_credenciales_loguea_causa(caplog):
    with caplog.at_level(logging.WARNING, logger=query_builder.__name__):
        result = query_builder.load_user_profiles(supabase_url="", supabase_key="")

    assert result.status == "no_credentials"
    assert result.rows == []
    assert result.ok is False
    assert any("user_profiles" in record.message and "SUPABASE" in record.message for record in caplog.records)


def test_load_user_profiles_error_de_consulta_loguea_excepcion(caplog):
    client = _FakeClient(error=RuntimeError("boom"))

    with caplog.at_level(logging.ERROR, logger=query_builder.__name__):
        result = query_builder.load_user_profiles(client=client)

    assert result.status == "query_error"
    assert result.rows == []
    assert "RuntimeError: boom" in result.detail
    assert any(record.levelno >= logging.ERROR and "user_profiles" in record.message for record in caplog.records)
    assert client.queried_tables == ["user_profiles"]


def test_load_user_profiles_cero_perfiles_loguea_warning(caplog):
    client = _FakeClient(data=[])

    with caplog.at_level(logging.WARNING, logger=query_builder.__name__):
        result = query_builder.load_user_profiles(client=client)

    assert result.status == "empty"
    assert result.rows == []
    assert any("0 perfiles" in record.message for record in caplog.records)


def test_load_user_profiles_ok_devuelve_filas():
    rows = [{"stack": ["Java"], "experiencia_anos": 2}]
    client = _FakeClient(data=rows)

    result = query_builder.load_user_profiles(client=client)

    assert result.status == "ok"
    assert result.ok is True
    assert result.rows == rows


def test_load_user_profiles_filas_inyectadas_no_consultan_supabase():
    result = query_builder.load_user_profiles(rows=[{"stack": ["Java"], "experiencia_anos": 2}])

    assert result.status == "injected"
    assert result.ok is True
    assert len(result.rows) == 1


def test_builder_sin_credenciales_reporta_causa_y_mantiene_urls_fail_safe(caplog):
    builder = SearchQueryBuilder()

    with caplog.at_level(logging.WARNING, logger=query_builder.__name__):
        urls = builder.build_urls("getonbrd")

    assert urls == []
    assert builder.profile_load.status == "no_credentials"
    assert any("sin perfiles" in record.message for record in caplog.records)


def test_builder_con_error_de_consulta_no_lo_traga_silenciosamente(caplog):
    builder = SearchQueryBuilder(client=_FakeClient(error=RuntimeError("network down")))

    with caplog.at_level(logging.ERROR, logger=query_builder.__name__):
        builder.build_urls("hireline")

    assert builder.profile_load.status == "query_error"
    assert any(record.levelno >= logging.ERROR for record in caplog.records)
