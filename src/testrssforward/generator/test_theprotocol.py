#
# Copyright (c) 2023, Arkadiusz Netczuk <dev.arnet@gmail.com>
# All rights reserved.
#
# This source code is licensed under the BSD 3-Clause license found in the
# LICENSE file in the root directory of this source tree.
#

import unittest


class TheProtocolTest(unittest.TestCase):
    def setUp(self):
        ## Called before testfunction is executed
        pass

    def tearDown(self):
        ## Called after testfunction was executed
        pass

    # def test_add_offer(self):
    #     content = read_data("german.html")
    #     job_processor = TheProtocolOffersProcessor("offer")
    #     job_processor.init_feed()
    #     job_processor.add_offer(content=content)
    #
    #     # expect no exception
    #     dumps_feed_gen(job_processor.feed_gen)
