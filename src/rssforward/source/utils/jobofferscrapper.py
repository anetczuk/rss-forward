# MIT License
#
# Copyright (c) 2024 Arkadiusz Netczuk <dev.arnet@gmail.com>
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

import logging
from abc import ABC, abstractmethod
import pprint
import datetime as dt
from typing import Any

from feedgen.feed import FeedGenerator

from rssforward.utils import normalize_string, escape_html
from rssforward.rss.utils import init_feed_gen, dumps_feed_gen


_LOGGER = logging.getLogger(__name__)


## ============================================================


class JobOfferData:
    def __init__(self, **kwargs: dict[str, Any]):
        self.url: str = ""  # URL to offer
        self.id: str = ""
        self.date_posted: str = ""
        self.posted_datetime: dt.datetime = None
        self.valid_through: str = ""  # end date
        self.title: str = ""
        self.company: str = ""
        self.salary: str = ""
        # self.location: str = ""
        self.description: list[tuple[str, str]] = []

        for key, value in kwargs.items():
            self[key] = value
            # setattr(self, key, value)

    def __getitem__(self, key):
        """Get implementation."""
        if not hasattr(self, key):
            message = f"not found: {key}"
            raise AttributeError(message)
        return getattr(self, key)

    def __setitem__(self, key, value):
        """Set implementation."""
        if not hasattr(self, key):
            message = f"not found: {key}"
            raise AttributeError(message)
        setattr(self, key, value)

    def __repr__(self):
        """Repr implementation."""
        return pprint.pformat(self.__dict__)

    __str__ = __repr__

    def add_description(self, section_name, content):
        self.description.append((section_name, content))

    def is_old(self, recent_days: int) -> bool:
        curr_time = dt.datetime.now(tz=dt.timezone.utc)
        time_diff = curr_time - self.posted_datetime
        diff_days = time_diff.total_seconds() / (60 * 60 * 24)
        return diff_days > recent_days

    def get_offer_html(self) -> str:
        offer_id = self.id

        offer_salary = self.salary
        if not offer_salary:
            offer_salary = escape_html("<unknown>")
            offer_salary = f"<i>{offer_salary}</i>"

        description = ""
        for section_name, section_content in self.description:
            # item_desc = normalize_string(item_desc)
            # item_desc = convert_to_html(item_desc)
            if section_name:
                description += f"<div><b>{section_name}:</b></div>\n"
            if section_content or section_name:
                content = section_content
                if not content:
                    content = escape_html("<empty>")
                    content = f"<i>{content}</i>"
                description += f"""\
<div>{content}</div>
"""
        item_desc = normalize_string(description)

        data_string = pprint.pformat(self)
        data_string = escape_html(data_string)

        return f"""\
<b>Salary:</b> {offer_salary}

<br/>
<br/>

{item_desc}

<br/>
===================================================================
<br/>
<br/>

<div>
<b>Raw data:</b><br/>
ID: {offer_id}<br/>
Data:<br/>
<pre>
{data_string}
</pre>
</div>"""


## ================================================================


class JobOffersProcessor(ABC):   

    type OfferDataCacheDict = dict[str, JobOfferData]

    def __init__(self, author, label, main_url, recent_days=777):
        self.author = author
        self.label = label
        self.main_url = main_url
        self.recent_days = recent_days
        self.feed_gen: FeedGenerator = None

        # implementation of simple cache
        self.visited_offers_urls: self.OfferDataCacheDict = {}

    def init_feed(self):
        if not self.feed_gen:
            self.feed_gen = init_feed_gen(self.main_url)
            self.feed_gen.title(self.label)
            self.feed_gen.description(self.label)

    def get_offers_content(self, filter_url: str, items_num: int) -> str:
        offers_content_tags = self.get_offers_links(filter_url, items_num)

        self.init_feed()

        for offer_item in offers_content_tags:
            to_continue = self.add_offer(offer_item)
            if not to_continue:
                break

        return dumps_feed_gen(self.feed_gen)

    # return True to continue, otherwise to brake
    def add_offer(self, offer_url: str) -> bool:
        # sleep_random(4)

        data_dict: JobOfferData = self.visited_offers_urls.get(offer_url)
        if data_dict:
            _LOGGER.info("using offer cache for: %s", offer_url)
        else:
            data_dict = self.get_offer_info(offer_url)
            self.visited_offers_urls[offer_url] = data_dict

        if data_dict.is_old(self.recent_days):
            ## do not add older offers - on the site refreshed/renewed offers change its ID, so
            ## the offer will appear again in RSS with original publish date
            _LOGGER.warning("skipping offer - older than 7 days, publish date: %s", data_dict.posted_datetime)
            return False

        self.add_offer_to_feed(data_dict)
        return True

    # return True to continue
    def add_offer_to_feed(self, data_dict: JobOfferData):
        try:
            offer_id = data_dict["id"]
            if not offer_id:
                ## invalid offer link
                _LOGGER.warning("skipping offer - no ID")
                return

            offer_url = data_dict["url"]
            offer_title = data_dict.title
            item_date: dt.datetime = data_dict.posted_datetime
            offer_company = data_dict.company
            item_desc = data_dict.get_offer_html()  # fill description

            ########

            feed_item = self.feed_gen.add_entry()
            feed_item.id(offer_id)
            feed_item.title(f"{self.label}: {offer_company} - {offer_title}")
            feed_item.author({"name": self.author, "email": self.author})
            feed_item.content(item_desc)
            feed_item.pubDate(item_date)  # fill publish date
            feed_item.link(href=offer_url, rel="alternate")
            # feed_item.link( href=offer_url, rel='via')        # does not work in thunderbird

        except KeyError:
            pprint.pprint(data_dict)  # noqa: T203
            raise

    # ====================================

    @abstractmethod
    def get_offers_links(self, items_url: str, items_num: int) -> list[str]:
        pass

    @abstractmethod
    def get_offer_info(self, offer_url: str) -> JobOfferData:
        pass
