"""RoamLoop synthetic scheduling tasks. SDK plugins load only when requested."""

__all__ = ["RoamLoopTaskset", "RoamLoopEnv"]


def __getattr__(name):
    if name in __all__:
        from . import vf_adapter

        return getattr(vf_adapter, name)
    raise AttributeError(name)
