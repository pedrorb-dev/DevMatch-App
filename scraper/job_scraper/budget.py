"""Presupuesto de peticiones HTTP por spider dentro de un run del scraper.

``run_spiders`` reparte el total (``REQUEST_BUDGET``) entre los spiders activos
y entrega a cada uno su propia instancia. Cada ``acquire()`` consume una
petición y, al agotarse, el spider deja de encolar trabajo.
"""


class RequestBudget:
    def __init__(self, limit):
        limit = int(limit)
        if limit < 0:
            raise ValueError("El límite de peticiones no puede ser negativo")
        self.limit = limit
        self.used = 0

    def acquire(self, amount=1):
        """Reserva ``amount`` peticiones. Devuelve False si no caben todas."""
        amount = int(amount)
        if amount < 0:
            raise ValueError("El consumo de peticiones no puede ser negativo")
        if self.used + amount > self.limit:
            return False
        self.used += amount
        return True

    @property
    def remaining(self):
        return max(0, self.limit - self.used)

    def __repr__(self):
        return f"RequestBudget(used={self.used}, limit={self.limit})"
