"""Canonical chapter subsection blueprints and life-sphere chapter mappings."""

from typing import Dict, List, Tuple

from common.chapters import get_chapter_blueprints
from common.spheres import get_sphere_chapter_map

# Canonical subsection blueprints derived from common.chapters SSOT:
# (slug, title, default_spheres, keywords)
CHAPTER_BLUEPRINTS: Dict[str, List[Tuple[str, str, List[str], List[str]]]] = get_chapter_blueprints()

# Life sphere chapter keys -> (sphere_letter, canonical_title) derived from common.spheres SSOT
SPHERE_CHAPTER_MAP: Dict[str, Tuple[str, str]] = get_sphere_chapter_map()
