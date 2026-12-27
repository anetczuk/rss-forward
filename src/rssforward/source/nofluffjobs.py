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
            content = get_offers_content(filter_label, filter_url, filter_items, filter_days)
            ret_dict[outfile] = content
        return ret_dict


def get_offers_content(label, filter_url, filter_items, recent_days=777, *, throw=True):
    offers_links_list: list[str] = get_offers_links(filter_url, filter_items, throw=throw)
    if not offers_links_list:
        return None

    feed_gen: FeedGenerator = init_feed_gen(MAIN_URL)
    feed_gen.title(label)
    feed_gen.description(label)

    for offer_link in offers_links_list:
        to_continue = add_offer(feed_gen, label, offer_link, recent_days)
        if not to_continue:
            break

    try:
        content = dumps_feed_gen(feed_gen)
    except ValueError:
        _LOGGER.error("unable to dump feed, content:\n%s", feed_gen)
        raise

    return content


def add_offer(feed_gen, label, offer_url, recent_days) -> bool:
    _LOGGER.info("getting offer details: %s", offer_url)
    data_dict = get_offer_info(offer_url)

    offer_id = data_dict["id"]
    offer_title = data_dict["title"]
    offer_company = data_dict["company"]
    offer_published = data_dict["date_posted"]

    item_date = string_to_date(offer_published)
    curr_time = datetime.datetime.now(tz=datetime.timezone.utc)
    time_diff = curr_time - item_date
    diff_days = time_diff.total_seconds() / (60 * 60 * 24)
    if diff_days > recent_days:
        ## do not add older offers - on the site refreshed/renewed offers change its ID, so
        ## the offer will appear again in RSS with original publish date
        _LOGGER.debug("skipping old offer, pub date: %s", item_date)
        return False

    item_desc = offer_to_html(data_dict)    # fill description

    ########

    feed_item = feed_gen.add_entry()

    # data_hash = calculate_dict_hash(data_dict)
    # calculating hash from data dict is to "fragile"
    # add date to prevent hash collision (very unlikely, but still...)
    feed_item.id(offer_id)

    feed_item.title(f"{label}: {offer_company} - {offer_title}")
    feed_item.author({"name": "justjoin.it", "email": "justjoin.it"})
    feed_item.content(item_desc)
    feed_item.pubDate(item_date)                        # fill publish date
    feed_item.link(href=offer_url, rel="alternate")
    # feed_item.link( href=desc_url, rel='via')        # does not work in thunderbird
    
    return True


def offer_to_html(data_dict: dict[str, str]) -> str:
    offer_id = data_dict["id"]
    offer_reqs = data_dict["requirements"]
    offer_specs = "\n".join( data_dict["specs"] )
    offer_desc = data_dict["description"]
    offer_salary = data_dict["salary"]

    item_reqs = offer_reqs
    item_reqs = normalize_string(item_reqs)
    item_reqs = convert_to_html(item_reqs)

    item_specs = offer_specs
    item_specs = normalize_string(item_specs)
    item_specs = convert_to_html(item_specs)

    item_desc = offer_desc
    item_desc = normalize_string(item_desc)
    item_desc = convert_to_html(item_desc)

    data_string = pprint.pformat(data_dict)
    data_string = escape_html(data_string)

    item_desc = f"""\
<b>Opis wymagań:</b>
<br/>
{item_reqs}

<b>Zakres obowiązków:</b>
<br/>
{item_specs}

<br/>
<br/>

<b>Opis oferty:</b>

{item_desc}

<br/>
<br/>

<div>
<b>Raw data:</b><br/>
ID: {offer_id}<br/>
Data:<br/>
<pre>
{data_string}
</pre>
</div>
"""

    if offer_salary:
        item_desc = f"""\
<b>Salary:</b> {offer_salary}

<br/>

{item_desc}
"""

    return item_desc


# ============================================================


def get_offers_links(filter_url, items_num_to_fetch, *, throw=True) -> dict[str, Any]:
    # sleep_random(4)
    _LOGGER.info("getting offers list from: %s", filter_url)
    response = requests.get(filter_url, headers=HEADERS, timeout=10)

    if response.status_code not in (200, 204):
        if throw:
            message = f"unable to get data: {response.status_code}"
            raise RuntimeError(message)
        return None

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

    recent_items = min(items_num_to_fetch, len(all_postings))
    offers_links_list = all_postings[-recent_items:]
    return offers_links_list


def get_offer_info(offer_link) -> dict[str, str]:
    response = requests.get(
        offer_link,
        headers=HEADERS,
        timeout=20
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    result = {
        "id": "",
        "url": offer_link,
        "title": "",
        "company": "",
        "location": "",
        "salary": "",
        "experience": "",
        "employment_type": "",
        "contract_type": "",
        "work_mode": "",
        "date_posted": "",
        "valid_through": "",
        "specs": [],
        "description": "",
    }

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

    # job_postings = []
    # for script in soup.find_all("script", type="application/ld+json"):
    #     try:
    #         data = json.loads(script.string or script.get_text())
    #         if isinstance(data, list):
    #             items = data
    #         else:
    #             items = data.get("@graph", [data])
    #
    #         for item in items:
    #             if item.get("@type") != "JobPosting":
    #                 continue
    #             job_postings.append(item)
    #
    #     except (json.JSONDecodeError, AttributeError, TypeError):
    #         continue

    job_posted = []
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

                job_posted.append(item_data)

                data_posted = item_data["posted"]  ## timestamp
                data_posted /= 1000  ## convert from millis to seconds
                post_date = timestamp_to_date(data_posted)

                result["id"] = f"""{item_data["id"]}_{data_posted}"""
                result["title"] = item_data["title"]
                result["company"] = item_data["company"]["name"]
                result["date_posted"] = str( post_date.date() )
                result["description"] = item_data["details"]["description"]

                specs = item_data["specs"]
                daily_tasks = specs.get("dailyTasks")
                if daily_tasks:
                    result["specs"] = daily_tasks
                result["requirements"] = item_data["requirements"]["description"]
                result["benefits"] = item_data["benefits"]["benefits"]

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
