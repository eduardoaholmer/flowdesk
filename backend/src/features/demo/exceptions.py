from src.core.exceptions import RateLimitedError


class DemoCapacityReachedError(RateLimitedError):
    """Teto de sandboxes ativos atingido (`DEMO_MAX_ACTIVE_SANDBOXES`, ADR-078,
    Decisão 7). Com o teto em 0 a demo fica desligada e a resposta é a mesma: para
    o visitante, as duas situações pedem a mesma ação (tentar mais tarde)."""

    code = "demo_capacity_reached"
    message = "A demo não está disponível agora. Tente novamente em alguns minutos."
