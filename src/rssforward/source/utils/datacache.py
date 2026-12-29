#
# Copyright (c) 2026, Arkadiusz Netczuk <dev.arnet@gmail.com>
# All rights reserved.
#
# This source code is licensed under the BSD 3-Clause license found in the
# LICENSE file in the root directory of this source tree.
#

import logging
import math
from typing import Any

from cachetools import TTLCache

_LOGGER = logging.getLogger(__name__)


class DataCache:
    def __init__(self, ttl_hours: int = 24):
        self.cache: dict[Any, Any] = TTLCache(maxsize=math.inf, ttl=ttl_hours * 60 * 60)

    def __setitem__(self, key, value):
        """Set value in form of dict setter."""
        self.cache[key] = value

    def get(self, key, default=None):
        return self.cache.get(key, default)

    def setdefault(self, key, default):
        return self.cache.setdefault(key, default)

    def set(self, key, value):  # noqa: A003
        self.cache[key] = value
