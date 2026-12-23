"""The optional Hermes provider is imported only when a host registers it."""

from .client import EternityX

__all__ = ["EternityX", "register"]


def register(ctx):
    from .provider import EternityXProvider

    ctx.register_memory_provider(EternityXProvider())
