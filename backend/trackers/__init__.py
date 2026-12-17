"""Pluggable tracker adapter registry for VSL Funnel Analytics."""
import importlib

from .base import TrackerAdapter
from .keitaro import KeitaroAdapter


def get_adapter(name='keitaro', timezone='Europe/Moscow'):
    """Return a TrackerAdapter instance by built-in name or 'module:Class'."""
    key = (name or 'keitaro').strip()
    if key.lower() == 'keitaro':
        return KeitaroAdapter(timezone=timezone)
    if key.lower() in ('postback', 'standalone', 'none'):
        return None
    if ':' in key:
        mod_name, cls_name = key.split(':', 1)
        mod = importlib.import_module(mod_name)
        cls = getattr(mod, cls_name)
        return cls(timezone=timezone)
    raise ValueError('Unknown tracker adapter: %s' % key)


__all__ = ['TrackerAdapter', 'KeitaroAdapter', 'get_adapter']
