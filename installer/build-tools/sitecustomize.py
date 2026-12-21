"""Обход зависания WMI при сборке.

На этой машине запросы WMI не отвечают: `platform.system()` через
`platform._wmi_query` висит бесконечно, и любой `pip install`/`pip download`
замирает до убийства процесса. Проверено faulthandler-дампом:
platform.py:327 -> _wmi_query -> _win32_ver -> uname -> system -> pip user_agent.

Модуль подставляется через PYTHONPATH только на время сборки. Патч заставляет
platform() упасть в штатный резервный путь (sys.getwindowsversion + ver),
который WMI не трогает. На работу приложения не влияет.
"""
from __future__ import annotations

import platform


def _wmi_disabled(*args: object, **kwargs: object) -> None:
    raise OSError("WMI disabled by installer/build-tools/sitecustomize.py")


platform._wmi_query = _wmi_disabled  # type: ignore[attr-defined]
