#!/usr/bin/env python3
#
# MIT License
#
# Copyright (c) 2021 Arkadiusz Netczuk <dev.arnet@gmail.com>
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#

import contextlib

with contextlib.suppress(ImportError):
    ## following import success only when file is directly executed from command line
    ## otherwise will throw exception when executing as parameter for "python -m"
    # pylint: disable=E0401,W0611
    # ruff: noqa: F401
    import __init__

    ## when import fails then it means that the script was executed indirectly
    ## in this case __init__ is already loaded

import sys
import logging

# import pprint

from rssforward import logger
from rssforward.utils import write_data
from rssforward.source.theprotocol import TheProtocolOffersProcessor
from rssforward.source.utils.jobofferscrapper import JobOfferData

_LOGGER = logging.getLogger(__name__)


def main():
    logger.configure_console()

    main_url = "https://theprotocol.it/filtry/c++;t/warszawa;wp?sort=date?sort=date"

    jobs_processor = TheProtocolOffersProcessor("theprotocol test", "main-url")

    offers_links = jobs_processor.get_offers_links(main_url, 20)
    if not offers_links:
        _LOGGER.error("FAILED - no offers")
        sys.exit(1)

    import pprint
    pprint.pprint( offers_links )

    offer = offers_links[0]
    offer_info: JobOfferData = jobs_processor.get_offer_info(offer)
    if not offer_info:
        _LOGGER.error("FAILED - no offer info")
        sys.exit(1)
    
    pprint.pprint( offer_info )

    desc = offer_info.get_offer_html()
    if not desc:
        _LOGGER.error("FAILED - no desc")
        sys.exit(1)

    # ruff: noqa: S108
    out_file = "/tmp/theprotocol.html"
    write_data(out_file, desc)
    print(f"description stored in file://{out_file}")
    
    feed_xml = jobs_processor.get_offers_content(main_url, 2)
    out_file = "/tmp/theprotocol.xml"
    write_data(out_file, feed_xml)
    print(f"feed XML stored in file://{out_file}")


if __name__ == "__main__":
    main()
