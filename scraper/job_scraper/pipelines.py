import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from itemadapter import ItemAdapter
from scrapy.exceptions import DropItem
from supabase import create_client

from job_scraper import geocode, stack_catalog
from job_scraper.stats import ScrapeRunStats
from job_scraper.utils import sectionizer


logger = logging.getLogger(__name__)


def _compile_stack_pattern(pattern):
    """Convierte un patrón literal del catálogo en regex con límites de palabra."""
    regex = re.escape(pattern).replace(r"\ ", r"\s+")
    if pattern[:1].isalnum() or pattern[:1] == "_":
        regex = r"\b" + regex
    if pattern[-1:].isalnum() or pattern[-1:] == "_":
        regex += r"\b"
    else:
        regex += r"(?!\w)"
    return regex


def _strip_accents(text):
    normalized = unicodedata.normalize("NFD", text or "")
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")


def _normalize_text(text):
    return re.sub(r"\s+", " ", _strip_accents(str(text or "")).lower()).strip()


# Compilados una sola vez: los reutilizan el filtro TI y el enriquecimiento.
COMPILED_STACK_PATTERNS = [
    (_compile_stack_pattern(pattern), canonical)
    for pattern, canonical in stack_catalog.STACK_PATTERNS
]

# Roles que delatan una vacante de TI aunque el texto no nombre tecnologías
# concretas del catálogo. El texto se normaliza antes de evaluarlos (sin
# acentos, en minúsculas).
TI_ROLE_PATTERNS = [
    r"\bdesarrollo\b",
    r"\bdesarrollador(?:a|es)?\b",
    r"\bprogramador(?:a|es)?\b",
    r"\bprogramacion\b",
    r"\bingenieria\b",
    r"\bingenier[oa]s?\b",
    r"\bsoftware\b",
    r"\bdeveloper\b",
    r"\bengineer\b",
    r"\bback[- ]?end\b",
    r"\bfront[- ]?end\b",
    r"\bfull[- ]?stack\b",
    r"\bdevops\b",
    r"\bdatos\b",
    r"\bcientific[oa] de datos\b",
    r"\banalista de (?:sistemas|datos|data|software|ti)\b",
    r"\barquitecto de (?:software|sistemas|datos)\b",
    r"\bsoporte (?:tecnico|de sistemas|ti|it)\b",
    r"\btecnologias?\b",
    r"\bsistemas\b",
    r"\bti\b",
    r"\bit\b",
    r"\btech\b",
    r"\bqa\b",
    r"\btest(?:er|ing)?\b",
    r"\bautomatizacion\b",
    r"\bmobile\b",
    r"\baplicaciones\b",
    r"\bweb\b",
    r"\bcloud\b",
    r"\bciberseguridad\b",
    r"\bseguridad informatica\b",
]


class DataCleaningPipeline:
    def _clean_string(self, value):
        if value is None:
            return ""
        if isinstance(value, (list, tuple)):
            value = " ".join(str(v) for v in value if v is not None)
        # Remove tags if any HTML slipped through and collapse whitespace
        text = re.sub(r"<[^>]+>", " ", str(value))
        text = re.sub(r"\s+", " ", text).strip()
        return text

    def _canonical_url(self, value):
        text = self._clean_string(value)
        # Primero el fragmento: puede contener `?` o `#` extra.
        text = text.split("#", 1)[0]
        text = text.split("?", 1)[0]
        return text.strip()

    def _clean_list(self, value):
        if value is None:
            return []
        if isinstance(value, str):
            items = re.split(r"\n+|[•]", value)
        elif isinstance(value, (list, tuple)):
            items = list(value)
        else:
            items = [value]
        cleaned = []
        seen = set()
        for item in items:
            text = self._clean_string(item)
            text = re.sub(r"^[\-–—*·]+\s*", "", text).strip()
            if not text:
                continue
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(text)
        return cleaned

    def _is_tech_role(self, adapter):
        """Filtro TI: descarta vacantes que no son de tecnología.

        Se evalúa antes de geocodificar/upsert para no gastar requests ni
        llenar `vacantes` con ofertas de otros sectores. Un título de TI, una
        tecnología del catálogo en título/descripción o un tag conocido basta.
        """
        titulo = _normalize_text(adapter.get("titulo"))
        descripcion = _normalize_text(adapter.get("descripcion"))

        if any(re.search(pattern, titulo) for pattern in TI_ROLE_PATTERNS):
            return True

        for pattern, _ in COMPILED_STACK_PATTERNS:
            if re.search(pattern, titulo) or re.search(pattern, descripcion):
                return True

        return any(
            stack_catalog.is_known_tech(tag)
            for tag in adapter.get("tags_tecnologias") or []
        )

    def process_item(self, item, spider):
        adapter = ItemAdapter(item)

        for field in ["titulo", "empresa", "modalidad_raw", "ubicacion_texto", "descripcion"]:
            adapter[field] = self._clean_string(adapter.get(field))

        adapter["url_oferta"] = self._canonical_url(adapter.get("url_oferta"))

        tags = adapter.get("tags_tecnologias") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in re.split(r"[,;/|]", tags) if t.strip()]
        cleaned_tags = []
        seen = set()
        for tag in tags:
            tag_clean = self._clean_string(tag)
            if tag_clean and tag_clean.lower() not in seen:
                seen.add(tag_clean.lower())
                cleaned_tags.append(tag_clean)
        adapter["tags_tecnologias"] = cleaned_tags

        adapter["requirements"] = self._clean_list(adapter.get("requirements"))
        adapter["benefits"] = self._clean_list(adapter.get("benefits"))

        if not adapter.get("titulo") or not adapter.get("url_oferta"):
            raise DropItem("Missing required field: titulo or url_oferta")

        if not self._is_tech_role(adapter):
            logger = getattr(spider, "logger", None)
            if logger is not None:
                logger.debug("Dropping non-IT vacancy: %s", adapter.get("url_oferta"))
            raise DropItem("Not a tech/IT vacancy")

        return item


class JobEnrichmentPipeline:
    # Derivadas del catálogo canónico; no hay listas de stacks duplicadas aquí.
    STACK_KEYWORDS = stack_catalog.STACK_KEYWORDS
    STACK_PATTERNS = COMPILED_STACK_PATTERNS

    # Pre-filtro por título/descripción; el texto se normaliza (minúsculas, sin acentos).
    ENTRY_LEVEL_PATTERNS = [
        r"\bsin experiencia\b",
        r"\bno experience\b",
        r"\bbecari[oa]s?\b",
        r"\bpracticantes?\b",
        r"\btrainees?\b",
        r"\bintern(?:ship)?s?\b",
        r"\bestadias?\b",
    ]

    SENIOR_PATTERNS = [
        r"\bsenior\b",
        r"\bsr\b\.?",
        r"\blead\b",
    ]

    def __init__(self):
        # Una sola caché de ciudades para todos los items del scrapeo.
        self.geocode_cache = geocode.load_cache()

    def _detect_modalidad(self, adapter):
        text = _normalize_text(
            " ".join(
                [
                    str(adapter.get("modalidad_raw") or ""),
                    str(adapter.get("ubicacion_texto") or ""),
                    str(adapter.get("descripcion") or ""),
                ]
            )
        )
        # Check híbrido/hybrid before remoto in case of mixed strings, but signals are explicit
        if re.search(r"\bhibrido\b|\bhibrid\b|\bhybrid\b", text):
            return "Híbrido"
        if re.search(r"\bremoto\b|\bremote\b|\btelecommute\b|\btelework\b|\bdesde casa\b|\bteletrabajo\b", text):
            return "Remoto"
        if re.search(r"\bpresencial\b|\bon[- ]?site\b|\bonsite\b", text):
            return "Presencial"
        return "Presencial"

    def _canonicalize_stack_token(self, token):
        return stack_catalog.canonical_tech(token)

    def _detect_stack(self, adapter):
        found = {}
        tags = adapter.get("tags_tecnologias") or []
        for tag in tags:
            canon = self._canonicalize_stack_token(tag)
            if canon:
                key = canon.lower()
                if key not in found:
                    found[key] = canon

        haystack = _normalize_text(f"{adapter.get('titulo') or ''} {adapter.get('descripcion') or ''}")
        matches = []
        for pattern, canonical in self.STACK_PATTERNS:
            for match in re.finditer(pattern, haystack):
                matches.append((canonical, match.start(), match.end()))

        # Un match contenido en otro de un stack más específico se descarta:
        # "react" dentro de "react native", "ruby" dentro de "ruby on rails", etc.
        shadowed = set()
        for index, (canonical, start, end) in enumerate(matches):
            for other_index, (other_canonical, other_start, other_end) in enumerate(matches):
                if index == other_index or canonical == other_canonical:
                    continue
                if (
                    other_start <= start
                    and end <= other_end
                    and (other_end - other_start) > (end - start)
                ):
                    shadowed.add(index)
                    break

        for index, (canonical, _, _) in enumerate(matches):
            if index in shadowed:
                continue
            key = canonical.lower()
            if key not in found:
                found[key] = canonical

        return list(found.values())

    # La edad o la trayectoria no son años de experiencia (SPEC datos).
    AGE_CONTEXT_PATTERNS = [
        r"\bedad\b",
        r"\bage\b",
        r"\banos en el mercado\b",
        r"\btrayectoria\b",
    ]

    @classmethod
    def _age_sentence(cls, text, start, end):
        """Aísla la cláusula que contiene la cifra para no mezclar frases."""
        previous = [
            pos
            for pos in (text.rfind(".", 0, start), text.rfind(";", 0, start), text.rfind("|", 0, start))
            if pos != -1
        ]
        begin = max(previous) + 1 if previous else 0
        following = [
            pos
            for pos in (text.find(".", end), text.find(";", end), text.find("|", end))
            if pos != -1
        ]
        finish = min(following) if following else len(text)
        return text[begin:finish]

    @classmethod
    def _is_age_context(cls, text, start, end):
        sentence = cls._age_sentence(text, start, end)
        return any(re.search(pattern, sentence) for pattern in cls.AGE_CONTEXT_PATTERNS)

    @staticmethod
    def _clamp_experiencia(value):
        """Cifras imposibles (p. ej. una edad) se tratan como sin experiencia."""
        return value if 0 <= value <= 10 else 0

    def _detect_experiencia_minima(self, adapter):
        text = _normalize_text(f"{adapter.get('titulo') or ''} {adapter.get('descripcion') or ''}")

        # 1. Años explícitos: "3 años", "2+ years", "1 a 3 años" (se toma el mínimo del rango)
        #    Se ignoran las cifras dentro de frases de edad/trayectoria.
        range_pattern = r"(\d{1,2})\s*(?:-|a|to)\s*(\d{1,2})\s*(?:anos|anios|ano|years?|yrs?)"
        for match in re.finditer(range_pattern, text):
            if self._is_age_context(text, match.start(), match.end()):
                continue
            return self._clamp_experiencia(min(int(match.group(1)), int(match.group(2))))

        explicit_pattern = r"(\d{1,2})\s*\+?\s*(?:anos|anios|ano|years?|yrs?)"
        for match in re.finditer(explicit_pattern, text):
            if self._is_age_context(text, match.start(), match.end()):
                continue
            return self._clamp_experiencia(int(match.group(1)))

        # 2. Indicador de entrada
        for pattern in self.ENTRY_LEVEL_PATTERNS:
            if re.search(pattern, text):
                return 0

        # 3. Indicador senior sin número
        for pattern in self.SENIOR_PATTERNS:
            if re.search(pattern, text):
                return 4

        # 4. Sin mención
        return 1

    def _is_mostly_english(self, text):
        sample = str(text or "")
        if len(sample) < 40:
            # short texts: rely on common english words
            words = re.findall(r"[a-zA-Z]+", _normalize_text(sample))
        else:
            words = re.findall(r"[a-zA-Z]+", sample.lower())
        if not words:
            return False
        english_common = {
            "the", "and", "with", "you", "for", "our", "are", "will", "experience", "team",
            "work", "knowledge", "skills", "development", "software", "engineer", "developer",
            "we", "in", "to", "of", "on", "as", "or", "be", "is", "at", "an", "this",
            "that", "from", "requirements", "responsibilities", "benefits", "about", "role",
            "looking", "years", "ability", "working", "position", "company", "job",
        }
        hits = sum(1 for w in words if w in english_common)
        # also consider absence of common spanish markers
        spanish_markers = re.findall(r"\b(de|la|el|y|en|con|para|que|los|las|del|experiencia|conocimientos|requisitos|responsabilidades|empresa|puesto)\b", _normalize_text(sample))
        if len(words) >= 30:
            return hits >= max(5, len(words) * 0.08) and len(spanish_markers) <= hits
        return hits >= 4 and len(spanish_markers) == 0

    def _detect_nivel_ingles(self, adapter):
        text = _normalize_text(f"{adapter.get('titulo') or ''} {adapter.get('descripcion') or ''}")
        # C1 / bilingual / native
        if re.search(r"\bbilingual\b|\bnativo\b|\bnative\b|\bc1\b", text):
            return "C1"
        # B2 / advanced / fluent
        if re.search(r"\bavanzado\b|\badvanced\b|\bfluent\b|\bfluido\b", text):
            return "B2"
        # B1 / intermediate / conversational / requisito explícito de inglés
        if re.search(
            r"\bintermedio\b|\bintermediate\b|\bconversational\b|\bconversacional\b"
            r"|\benglish required\b|\bingles requerido\b",
            text,
        ):
            return "B1"

        descripcion = str(adapter.get("descripcion") or "")
        if descripcion and self._is_mostly_english(descripcion):
            return "B1"
        return "No especificado"

    def _normalize_string_list(self, values):
        if not values:
            return []
        if isinstance(values, str):
            values = [values]
        cleaned = []
        seen = set()
        for v in values:
            if v is None:
                continue
            text = re.sub(r"<[^>]+>", " ", str(v))
            text = re.sub(r"\s+", " ", text).strip()
            text = re.sub(r"^[\-–—*·]+\s*", "", text).strip()
            if not text:
                continue
            key = _normalize_text(text)
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(text)
        return cleaned

    def process_item(self, item, spider):
        adapter = ItemAdapter(item)
        adapter["modalidad"] = self._detect_modalidad(adapter)
        adapter["stack_detectado"] = self._detect_stack(adapter)
        adapter["experiencia_minima"] = self._detect_experiencia_minima(adapter)
        adapter["nivel_ingles"] = self._detect_nivel_ingles(adapter)

        coords = geocode.geocode(adapter.get("ubicacion_texto"), self.geocode_cache)
        adapter["lat"] = coords[0] if coords else None
        adapter["lng"] = coords[1] if coords else None

        requirements = self._normalize_string_list(adapter.get("requirements") or [])
        benefits = self._normalize_string_list(adapter.get("benefits") or [])
        descripcion = str(adapter.get("descripcion") or "").strip()

        if (not requirements and not benefits) and descripcion:
            split = sectionizer.split_sections(descripcion)
            if split.get("requirements") or split.get("benefits"):
                requirements = split.get("requirements") or []
                benefits = split.get("benefits") or []
                descripcion = split.get("descripcion") or descripcion

        adapter["requirements"] = requirements
        adapter["benefits"] = benefits
        adapter["descripcion"] = descripcion
        return item


class SupabaseUpsertPipeline:
    def __init__(self, supabase_url, supabase_key, stats=None):
        self.supabase_url = (supabase_url or "").strip()
        self.supabase_key = (supabase_key or "").strip()
        self.client = None
        if stats is None:
            # Sin stats compartido no se crea una instancia nueva silenciosa:
            # se usa el respaldo del proceso y se avisa fuerte.
            logger.warning(
                "SupabaseUpsertPipeline construido sin ScrapeRunStats compartido; "
                "se usa la instancia de respaldo del proceso. El resumen final "
                "podría no reflejar estos conteos si el run usa otra instancia."
            )
            stats = ScrapeRunStats.shared_fallback()
        self.stats = stats

    @classmethod
    def from_crawler(cls, crawler):
        stats = crawler.settings.get("SCRAPE_RUN_STATS")
        if stats is None:
            spider_name = getattr(getattr(crawler, "spider", None), "name", None)
            if spider_name is None:
                spider_name = getattr(crawler.spidercls, "name", "unknown")
            logger.warning(
                "SupabaseUpsertPipeline no recibió SCRAPE_RUN_STATS "
                "(spider=%s); se usa la instancia compartida de respaldo. "
                "El resumen de run_spiders no verá estos conteos. "
                "Ejecuta el run con run_spiders.py para estadísticas fiables.",
                spider_name,
            )
            stats = ScrapeRunStats.shared_fallback()
        return cls(
            supabase_url=crawler.settings.get("SUPABASE_URL"),
            supabase_key=crawler.settings.get("SUPABASE_SERVICE_ROLE_KEY"),
            stats=stats,
        )

    def _is_new_url(self, url, spider):
        """Consulta si ``url_oferta`` ya existe antes de hacer el upsert.

        Un ``upsert`` devuelve 200 tanto al insertar como al actualizar, así que
        sin esta comprobación un run con 0 filas nuevas parece exitoso.
        """
        try:
            response = (
                self.client.table("vacantes")
                .select("id")
                .eq("url_oferta", url)
                .limit(1)
                .execute()
            )
            return not (getattr(response, "data", None) or [])
        except Exception as exc:
            # Fail-safe: ante duda no contamos la fila como nueva.
            spider.logger.warning("No se pudo verificar la URL %s: %s", url, exc)
            return False

    def open_spider(self, spider):
        if not self.supabase_url or not self.supabase_key:
            spider.logger.warning("SupabaseUpsertPipeline disabled: missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY.")
            self.client = None
            return
        self.client = create_client(self.supabase_url, self.supabase_key)
        spider.logger.info("SupabaseUpsertPipeline connected.")

    @staticmethod
    def _coerce_experiencia_minima(value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return 1

    @staticmethod
    def _coerce_coordenada(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def process_item(self, item, spider):
        if not self.client:
            return item
        adapter = ItemAdapter(item)
        payload = {
            "titulo": adapter.get("titulo") or "",
            "empresa": adapter.get("empresa") or "",
            "modalidad": adapter.get("modalidad") or "Presencial",
            "descripcion": adapter.get("descripcion") or "",
            "requirements": adapter.get("requirements") or [],
            "benefits": adapter.get("benefits") or [],
            "stack_detectado": adapter.get("stack_detectado") or [],
            "nivel_ingles": adapter.get("nivel_ingles") or "No especificado",
            "experiencia_minima": self._coerce_experiencia_minima(adapter.get("experiencia_minima")),
            "ubicacion_texto": adapter.get("ubicacion_texto") or "",
            "lat": self._coerce_coordenada(adapter.get("lat")),
            "lng": self._coerce_coordenada(adapter.get("lng")),
            "url_oferta": adapter.get("url_oferta") or "",
        }
        url = payload["url_oferta"]
        is_new = self._is_new_url(url, spider)
        try:
            self.client.table("vacantes").upsert(payload, on_conflict="url_oferta").execute()
        except Exception as exc:
            spider.logger.error("Failed to upsert vacante '%s': %s", url, exc)
            self.stats.record_failure(getattr(spider, "name", None))
            return item

        self.stats.record(getattr(spider, "name", None), url, is_new=is_new)
        return item

    def close_spider(self, spider):
        if not self.client:
            return
        try:
            # Exclude vacantes referenced by saved_jobs
            saved_resp = self.client.table("saved_jobs").select("job_id").execute()
            saved_rows = getattr(saved_resp, "data", None) or []
            saved_ids = {
                row.get("job_id")
                for row in saved_rows
                if isinstance(row, dict) and row.get("job_id")
            }

            cutoff = (datetime.now(timezone.utc) - timedelta(days=15)).isoformat()

            if saved_ids:
                # Fetch candidates and delete by the vacantes primary key (`id`).
                # `job_id` only exists in saved_jobs, so selecting/deleting by it
                # made this whole branch fail silently.
                old_resp = (
                    self.client.table("vacantes")
                    .select("id, created_at")
                    .lt("created_at", cutoff)
                    .execute()
                )
                old_rows = getattr(old_resp, "data", None) or []
                to_delete = [
                    row.get("id")
                    for row in old_rows
                    if isinstance(row, dict) and row.get("id") and row.get("id") not in saved_ids
                ]
                for vacante_id in to_delete:
                    self.client.table("vacantes").delete().eq("id", vacante_id).execute()
                spider.logger.info("Purged %d old vacantes (kept saved).", len(to_delete))
            else:
                self.client.table("vacantes").delete().lt("created_at", cutoff).execute()
                spider.logger.info("Purged old vacantes older than 15 days (no saved jobs).")
        except Exception as exc:
            spider.logger.error("Failed to purge old vacantes: %s", exc)
