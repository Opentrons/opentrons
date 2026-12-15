"""Pinned Python API level for runtime LLM configuration.

``extra.apiLevel`` on a mkdocs tag can lag the robot software release. The version
table in the synced docs lists API 2.31 as introduced in robot software 10.2.0.
That pair is the product default and Flex ceiling. The same table caps OT-2 at 2.28.
"""

from __future__ import annotations

DEFAULT_API_LEVEL: str = "2.31"
ROBOT_SOFTWARE_VERSION: str = "10.2.0"
OT2_MAX_API_LEVEL: str = "2.28"


def get_default_api_level() -> str:
    """Return the pinned product apiLevel (Flex default and ceiling)."""
    return DEFAULT_API_LEVEL
