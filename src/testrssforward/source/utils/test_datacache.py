#
# Copyright (c) 2026, Arkadiusz Netczuk <dev.arnet@gmail.com>
# All rights reserved.
#
# This source code is licensed under the BSD 3-Clause license found in the
# LICENSE file in the root directory of this source tree.
#

import unittest

import time

from rssforward.source.utils.datacache import DataCache


class DataCacheTest(unittest.TestCase):
    def setUp(self):
        ## Called before testfunction is executed
        pass

    def tearDown(self):
        ## Called after testfunction was executed
        pass

    def test_valid(self):
        cache = DataCache(1)
        key = "key"

        cache.set(key, 123)
        value = cache.get(key)
        self.assertEqual(value, 123)

    def test_not_set(self):
        cache = DataCache(1)
        key = "key"

        value = cache.get(key)
        self.assertEqual(value, None)

    def test_timeout(self):
        cache = DataCache(0)
        key = "key"

        cache.set(key, 123)
        time.sleep(0)
        value = cache.get(key)
        self.assertEqual(value, None)
