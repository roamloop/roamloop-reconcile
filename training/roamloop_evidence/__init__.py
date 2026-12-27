"""RoamLoop evidence gathering. SDK imports are optional."""

__all__ = ["EvidenceTaskset", "EvidenceEnv"]


def __getattr__(name):
    if name in __all__:
        from . import vf_adapter

        return getattr(vf_adapter, name)
    raise AttributeError(name)
