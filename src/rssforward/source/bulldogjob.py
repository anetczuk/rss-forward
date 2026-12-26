#
# Copyright (c) 2024, Arkadiusz Netczuk <dev.arnet@gmail.com>
# All rights reserved.
#
# This source code is licensed under the BSD 3-Clause license found in the
# LICENSE file in the root directory of this source tree.
#

# pylint: disable=E0401 (import-error)

import logging
import time
from enum import Enum, unique
import datetime

import random
import pprint
import json
import requests
from urllib.parse import urljoin
import re

from bs4 import BeautifulSoup

from rssforward.utils import convert_to_html, string_to_date, escape_html, normalize_string
from rssforward.rssgenerator import RSSGenerator
from rssforward.rss.utils import init_feed_gen, dumps_feed_gen

_LOGGER = logging.getLogger(__name__)


MAIN_URL = "https://bulldogjob.pl/"


HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/116.0"}  


@unique
class ParamsField(Enum):
    FILTER = "filter"
    LABEL = "label"
    URL = "url"
    ITEMSPERFETCH = "itemsperfetch"
    RECENTDAYS = "recentdays"
    OUTFILE = "outfile"


class BullDogJobGenerator(RSSGenerator):
    def __init__(self, params_dict=None):
        super().__init__()
        self.params = {}
        if params_dict:
            self.params = params_dict.copy()
        self.filters_list = self.params.get(ParamsField.FILTER.value)

    def authenticate(self, _login, _password):
        return True

    def generate(self) -> dict[str, str]:
        _LOGGER.info("========== running bulldogjob scraper ==========")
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


## ================================================================


def get_offers_content(label, filter_url, items_num, recent_days=777, *, throw=True) -> str:
    offers_content_tags = get_offers_links(filter_url, items_num, throw=throw)

    feed_gen = init_feed_gen(MAIN_URL)
    feed_gen.title(label)
    feed_gen.description(label)

    for offer_item in offers_content_tags:
        to_continue = add_offer(feed_gen, label, offer_item, recent_days)
        if not to_continue:
            break

    return dumps_feed_gen(feed_gen)


def add_offer(feed_gen, label, offer_url, recent_days) -> bool:
    # sleep_random(4)
    
    _LOGGER.info("getting offer details: %s", offer_url)
    data_dict = get_offer_info(offer_url)

    try:
        offer_id = data_dict["id"]
        if not offer_id:
            ## invalid offer link
            _LOGGER.warning("skipping offer - no ID")
            return True

        offer_title = data_dict["title"]
        offer_company = data_dict["company"]
        offer_published = data_dict["date_posted"]
        item_date: datetime.datetime = string_to_date(offer_published)
    
        curr_time = datetime.datetime.now(tz=datetime.timezone.utc)
        time_diff = curr_time - item_date
        diff_days = time_diff.total_seconds() / (60 * 60 * 24)
        if diff_days > recent_days:
            ## do not add older offers - on the site refreshed/renewed offers change its ID, so
            ## the offer will appear again in RSS with original publish date
            _LOGGER.warning("skipping offer - older than 7 days, publish date: %s", offer_published)
            return False

        item_desc = offer_to_html(data_dict)        # fill description

        ########
    
        feed_item = feed_gen.add_entry()
        feed_item.id(offer_id)
        feed_item.title(f"{label}: {offer_company} - {offer_title}")
        feed_item.author({"name": "bulldogjob.pl", "email": "bulldogjob.pl"})
        feed_item.content(item_desc)
        feed_item.pubDate(item_date)        # fill publish date    
        feed_item.link(href=offer_url, rel="alternate")
        # feed_item.link( href=offer_url, rel='via')        # does not work in thunderbird

    except KeyError:
        pprint.pprint(data_dict)
        raise
    
    return True


def offer_to_html(data_dict: dict[str, str]) -> str:
    offer_id = data_dict["id"]
    offer_desc = data_dict["description"]
    offer_salary = data_dict["salary"]
    
    item_desc = offer_desc
    item_desc = normalize_string(item_desc)
    item_desc = convert_to_html(item_desc)

    data_string = pprint.pformat(data_dict)
    data_string = escape_html(data_string)

    if offer_salary:
        item_desc = f"""\
<b>Salary:</b> {offer_salary}

<br/>

{item_desc}
"""

    item_desc = f"""\
{item_desc}

<br/>

<div>
ID: {offer_id}<br/>
Data:<br/>
<pre>
{data_string}
</pre>
</div>"""
    return item_desc


# ============================================================


def get_offers_links(main_url, items_num, *, throw=True):
    response = requests.get(main_url, headers=HEADERS, timeout=20)
    # response.raise_for_status()
    
    if response.status_code not in (200, 204):
        if throw:
            message = f"unable to get data: {response.status_code}"
            raise RuntimeError(message)
        return None
    
    soup = BeautifulSoup(response.text, "html.parser")
    
    offers_content_list = []
    
    for link in soup.find_all("a", href=True):
        href = link["href"]
        if "/companies/jobs/" in href and href != main_url:
            full_url = urljoin(main_url, href)
            offers_content_list.append(full_url)
    
    items_num = min(items_num, len(offers_content_list))
    offers_content_tags = offers_content_list[0:items_num]
    return offers_content_tags


def get_offer_info(offer_link) -> dict[str, str]:
    response = requests.get(
        offer_link,
        headers=HEADERS,
        timeout=20
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    match = re.search(r"/jobs/(\d+)", offer_link)
    offer_id = match.group(1) if match else ""

    result = {
        "id": offer_id,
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
        "description": "",
        "benefits": "",
    }

    # Extract JSON-LD structured data if available
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text())

            if isinstance(data, list):
                items = data
            else:
                items = data.get("@graph", [data])

            for item in items:
                if item.get("@type") != "JobPosting":
                    continue

                # import pprint
                # pprint.pprint(item)

                result["id"] = item["@id"]
                result["title"] = item["title"]
                result["company"] = item["hiringOrganization"]["name"]
                result["date_posted"] = item["datePosted"]
                result["valid_through"] = item["validThrough"]

                result["description"] = item["description"]
                result["benefits"] = item["benefits"]

                location = item.get("jobLocation", {})
                if isinstance(location, list):
                    location = location[0] if location else {}

                address = location.get("address", {})
                result["location"] = (
                    address.get("addressLocality", "")
                )

        except (json.JSONDecodeError, AttributeError, TypeError):
            continue

    # Extract information from page text
    page_text = soup.get_text("\n", strip=True)
    lines = [line.strip() for line in page_text.splitlines() if line.strip()]
    
    labels = {
        "experience": "Experience",
        "employment_type": "Employment Type",
        "contract_type": "Contract type",
        "work_mode": "Work mode",
        "location": "Location",
    }
    
    for key, label in labels.items():
        for i, line in enumerate(lines):
            if line.lower() == label.lower() and i + 1 < len(lines):
                result[key] = lines[i + 1]
                break

    # Extract salary
    text = soup.get_text(" ", strip=True)
    result["salary"] = extract_salary(text)

    return result


def extract_salary(page_text: str) -> str | None:
    # Supports:
    # From 20 400 PLN
    # 415 000 - 490 000 PLN
    # 415,000 - 490,000 PLN

    pattern = re.compile(
        r"(?:From\s*)?"
        r"(\d[\d\s.,]*)"
        r"(?:\s*[-–—]\s*(\d[\d\s.,]*))?"
        r"\s*(PLN|EUR|USD|GBP)\b",
        re.IGNORECASE
    )

    match = pattern.search(page_text)

    if not match:
        return None

    def parse_amount(value: str) -> int:
        return int(re.sub(r"\D", "", value))

    min_amount = parse_amount(match.group(1))
    max_amount = (
        parse_amount(match.group(2))
        if match.group(2)
        else None
    )

    currency = match.group(3).upper()

    # Search context before and after the salary
    salary_context = page_text[
        max(0, match.start() - 100):
        match.end() + 150
    ].lower()

    period = "unknown-period"
    if any(word in salary_context for word in ("month", "miesiąc")):
        period = "month"
    elif any(word in salary_context for word in ("year", "rok", "rocznie")):
        period = "year"
    elif any(word in salary_context for word in ("hour", "godzin")):
        period = "hour"

    contract = "unknown-contract"
    if any(word in salary_context for word in ("employment contract", "umowa o pracę")):
        contract = "Employment contract"
    elif "b2b" in salary_context:
        contract = "B2B"
    elif "+ vat" in salary_context:
        contract = "B2B"

    vat = "net + VAT" if "+ vat" in salary_context else None

    if max_amount is not None:
        salary = f"{min_amount} - {max_amount} {currency}"
    else:
        salary = f"{min_amount} {currency}"

    result = f"{salary} {period or ''}, {contract or ''}"

    if vat:
        result += f", {vat}"

    return result.strip(" ,")


## ================================================================


def sleep_random(max_seconds):
    # ruff: noqa: S311
    rand_secs = random.randint(1, max_seconds)  # nosec
    time.sleep(rand_secs)


# ============================================================


def get_generator(gen_params=None) -> RSSGenerator:
    return BullDogJobGenerator(gen_params)
