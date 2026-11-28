import platform
from typing import Any

import psutil


def system_health() -> dict[str, Any]:
    """Read-only system snapshot. Does not inspect processes, files or secrets."""
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "memory": {
            "total_bytes": memory.total,
            "available_bytes": memory.available,
            "percent_used": memory.percent,
        },
        "root_disk": {
            "total_bytes": disk.total,
            "free_bytes": disk.free,
            "percent_used": disk.percent,
        },
        "load_average": list(psutil.getloadavg()) if hasattr(psutil, "getloadavg") else None,
    }
