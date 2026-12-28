#
# Copyright (c) 2025, Arkadiusz Netczuk <dev.arnet@gmail.com>
# All rights reserved.
#
# This source code is licensed under the BSD 3-Clause license found in the
# LICENSE file in the root directory of this source tree.
#

# pylint: disable=E0401 (import-error)

import logging
from enum import Enum, unique
import datetime
from typing import Any

import json
import requests
from urllib.parse import urlparse
import pprint

from bs4 import BeautifulSoup

from feedgen.feed import FeedGenerator

from rssforward.utils import (
    timestamp_to_date,
    write_data,
)
from rssforward.utils import convert_to_html, stringiso_to_date, escape_html, normalize_string, string_to_date
from rssforward.rssgenerator import RSSGenerator
from rssforward.rss.utils import init_feed_gen, dumps_feed_gen, add_data_to_feed
from rssforward.source.utils.jobofferscrapper import JobOfferData, JobOffersProcessor

_LOGGER = logging.getLogger(__name__)


MAIN_NAME = "NoFluffJobs"
MAIN_URL = "https://nofluffjobs.com/"

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/116.0"}


@unique
class ParamsField(Enum):
    FILTER = "filter"
    LABEL = "label"
    URL = "url"
    ITEMSPERFETCH = "itemsperfetch"
    RECENTDAYS = "recentdays"
    OUTFILE = "outfile"


class NoFluffJobsGenerator(RSSGenerator):
    def __init__(self, params_dict=None):
        super().__init__()
        self.params = {}
        if params_dict:
            self.params = params_dict.copy()
        self.filters_list = self.params.get(ParamsField.FILTER.value)

    def authenticate(self, _login, _password):
        return True

    def generate(self) -> dict[str, str]:
        _LOGGER.info("========== running %s scraper ==========", MAIN_NAME)
        if self.filters_list is None:
            _LOGGER.info("nothing to get - no filters")
            return {}

        ret_dict = {}
        for filter_data in self.filters_list:
            filter_label = filter_data.get(ParamsField.LABEL.value)
            filter_url = filter_data.get(ParamsField.URL.value)
            filter_items = filter_data.get(ParamsField.ITEMSPERFETCH.value, 20)
            filter_days = filter_data.get(ParamsField.RECENTDAYS.value, 777)
            _LOGGER.info("accessing: %s with filter %s", filter_label, filter_url)
            outfile = filter_data.get(ParamsField.OUTFILE.value)

            jobs_processor = NoFluffJobsOffersProcessor(filter_label, filter_days)
            content = jobs_processor.get_offers_content(filter_url, filter_items)
            
            ret_dict[outfile] = content
        return ret_dict


class NoFluffJobsOffersProcessor(JobOffersProcessor):

    def __init__(self, label, recent_days=777):
        super().__init__("NoFluffJobs", label, MAIN_URL, recent_days)

    def get_offers_links(self, items_url, items_num) -> str:
        return get_offers_links(items_url, items_num)

    def get_offer_info(self, offer_url) -> JobOfferData:
        return get_offer_info(offer_url)


# ============================================================


def get_offers_links(items_url, items_num) -> str:
    # sleep_random(4)
    _LOGGER.info("getting offers list from: %s", items_url)
    response = requests.get(items_url, headers=HEADERS, timeout=10)

    if response.status_code not in (200, 204):
        message = f"unable to get data: {response.status_code}"
        raise RuntimeError(message)

    content_bytes = response.content
    content = content_bytes.decode("utf-8")
    soup = BeautifulSoup(content, "html.parser")

    all_postings = []

    # Extract JSON dictionaries from script tags
    for script in soup.find_all("script"):
        content = script.string or script.get_text()
        if not content:
            continue

        try:
            data_dict = json.loads(content)

            for _data_key, data_subdict in data_dict.items():
                if not isinstance(data_subdict, dict):
                    continue
                postings_list = data_subdict.get("postings", [])
                if not postings_list:
                    continue

                url_list = [
                    f"https://nofluffjobs.com/pl/job/{posting['url']}"
                    for posting in postings_list
                    if posting.get("url")
                ]
                
                all_postings.extend(url_list)

        except (json.JSONDecodeError, TypeError):
            continue

    recent_items = min(items_num, len(all_postings))
    offers_links_list = all_postings[-recent_items:]
    return offers_links_list


def get_offer_info(offer_url) -> JobOfferData:
    _LOGGER.info("getting offer details: %s", offer_url)

    response = requests.get(
        offer_url,
        headers=HEADERS,
        timeout=20
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    result = JobOfferData(url=offer_url)

    def as_string(value):
        if value is None:
            return ""

        if isinstance(value, str):
            return value

        if isinstance(value, (int, float)):
            return str(value)

        if isinstance(value, list):
            return ", ".join(filter(None, map(as_string, value)))

        if isinstance(value, dict):
            return str(value.get("name") or value.get("value") or "")

        return ""

    def format_salary(value):
        if not value:
            return ""
        if not isinstance(value, dict):
            return as_string(value)

        currency = value.get("currency", "")
        minimum = value.get("minValue", "")
        maximum = value.get("maxValue", "")

        if minimum and maximum:
            return f"{minimum}-{maximum} {currency}"

        value_dict = value.get("value", {})
        amount = value_dict.get("value")
        unit = value_dict.get("unitText")
        return f"{amount} {currency}/{unit}"

    ## old approach: using "application/ld+json" and checking for @type == JobPosting
    for script in soup.find_all("script", type="application/json"):
        try:
            data = json.loads(script.string or script.get_text())

        except (json.JSONDecodeError, AttributeError, TypeError):
            continue

        if isinstance(data, list):
            items = data
        else:
            items = data.get("@graph", [data])

        for item in items:
            for _item_key, item_data in item.items():
                try:
                    if "posted" not in item_data:
                        continue

                except (json.JSONDecodeError, AttributeError, TypeError):
                    continue

                # pprint.pprint(item_data)

                data_posted = item_data["posted"]  ## timestamp
                data_posted /= 1000  ## convert from millis to seconds
                post_date = timestamp_to_date(data_posted)

                result["id"] = f"""{item_data["id"]}_{data_posted}"""
                result["title"] = item_data["title"]
                result["company"] = item_data["company"]["name"]
                result["date_posted"] = str( post_date.date() )
                result.posted_datetime = post_date

                specs = item_data["specs"]
                daily_tasks = specs.get("dailyTasks")
                if daily_tasks:
                    daily_tasks = "</br>\n".join(daily_tasks)
                    result.add_description("Responsibilities", daily_tasks)
                result.add_description("Requirements", item_data["requirements"]["description"])
                result.add_description("Description", item_data["details"]["description"])
                
                benefits = item_data["benefits"]["benefits"]
                benefits = "</br>\n".join(benefits)
                result.add_description("Benefits", benefits)

                salary_description = ""
                salary_data = item_data["essentials"]

                salary_data = salary_data["originalSalary"]
                salary_currency = salary_data.get("currency")
                if salary_currency:
                    salary_types = salary_data["types"]
                    for sal_type, sal_type_data in salary_types.items():
                        sal_range = sal_type_data.get("range")
                        if not sal_range:
                            continue
                        sal_period = sal_type_data["period"]
                        salary_description = f"{sal_type}: {sal_range} {salary_currency} / {sal_period}"
                    result["salary"] = salary_description

    return result


# ============================================================


def get_generator(gen_params=None) -> RSSGenerator:
    return NoFluffJobsGenerator(gen_params)
