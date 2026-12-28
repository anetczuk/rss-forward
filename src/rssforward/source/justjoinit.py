#
# Copyright (c) 2024, Arkadiusz Netczuk <dev.arnet@gmail.com>
# All rights reserved.
#
# This source code is licensed under the BSD 3-Clause license found in the
# LICENSE file in the root directory of this source tree.
#

# pylint: disable=E0401 (import-error)

import logging
from enum import Enum, unique
import datetime

import pprint
import json
import requests
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from rssforward.utils import convert_to_html, stringiso_to_date, escape_html, normalize_string
from rssforward.rssgenerator import RSSGenerator
from rssforward.rss.utils import init_feed_gen, dumps_feed_gen
from rssforward.source.utils.jobofferscrapper import JobOfferData, JobOffersProcessor

_LOGGER = logging.getLogger(__name__)


MAIN_URL = "https://justjoin.it/"


HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/116.0",
    "Version": "2",
}


@unique
class ParamsField(Enum):
    FILTER = "filter"
    LABEL = "label"
    URL = "url"
    ITEMSPERFETCH = "itemsperfetch"
    RECENTDAYS = "recentdays"
    OUTFILE = "outfile"


class JustJoinItGenerator(RSSGenerator):
    def __init__(self, params_dict=None):
        super().__init__()
        self.params = {}
        if params_dict:
            self.params = params_dict.copy()

        self.filters_list = self.params.get(ParamsField.FILTER.value)

    def authenticate(self, _login, _password):
        return True

    def generate(self) -> dict[str, str]:
        _LOGGER.info("========== running justjoinit scraper ==========")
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
            
            jobs_processor = JustJoinOffersProcessor(filter_label, filter_days)
            content = jobs_processor.get_offers_content(filter_url, filter_items)
            
            ret_dict[outfile] = content
        return ret_dict


class JustJoinOffersProcessor(JobOffersProcessor):

    def __init__(self, label, recent_days=777):
        super().__init__("justjoin.it", label, MAIN_URL, recent_days)

    def get_offers_links(self, items_url, items_num) -> str:
        return get_offers_links(items_url, items_num)

    def get_offer_info(self, offer_url) -> JobOfferData:
        return get_offer_info(offer_url)


# ============================================================


def get_offers_links(items_url, items_num) -> str:
    response = requests.get(items_url, headers=HEADERS, timeout=20)
    response.raise_for_status()
    
    soup = BeautifulSoup(response.text, "html.parser")
    
    offers = []
    
    for link in soup.select("a.offer-card[href]"):
        href = link["href"]
        offers.append(urljoin(items_url, href))

    items_num = min(items_num, len(offers))
    json_offers_list = offers[0:items_num]
    return json_offers_list


def get_offer_info(offer_url) -> JobOfferData:
    _LOGGER.info("getting offer details: %s", offer_url)

    response = requests.get(
        offer_url,
        headers=HEADERS,
        timeout=20
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    offer_slug = urlparse(offer_url).path.rstrip("/").split("/")[-1]

    result = JobOfferData(url=offer_url)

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

                # pprint.pprint(item)

                posted_date = item["datePosted"]
                result["id"] = f"{posted_date}_{offer_slug}"
                result["title"] = item["title"]
                result["company"] = item["hiringOrganization"]["name"]

                result["date_posted"] = posted_date
                result.posted_datetime = stringiso_to_date(posted_date)

                result["valid_through"] = item["validThrough"]

                # result["description"] = item["description"]
                result.add_description("Description", item["description"])

                location = item.get("jobLocation", {})
                if isinstance(location, list):
                    location = location[0] if location else {}

                address = location.get("address", {})
                result["location"] = (
                    address.get("addressLocality", "")
                )

        except (json.JSONDecodeError, AttributeError, TypeError):
            continue

    ## Extract information from page text
    # page_text = soup.get_text("\n", strip=True)
    # lines = [line.strip() for line in page_text.splitlines() if line.strip()]
    #
    # labels = {
    #     "experience": "Experience",
    #     "employment_type": "Employment Type",
    #     "contract_type": "Contract type",
    #     "work_mode": "Work mode",
    #     "location": "Location",
    # }
    #
    # for key, label in labels.items():
    #     for i, line in enumerate(lines):
    #         if line.lower() == label.lower() and i + 1 < len(lines):
    #             result[key] = lines[i + 1]
    #             break

    # Extract salary
    text = soup.get_text(" ", strip=True)
    result["salary"] = extract_salary(text)

    return result


def extract_salary(page_text: str) -> str | None:
    text = page_text.replace("\xa0", " ").replace("\u202f", " ")

    # Normalize whitespace but preserve logical separation.
    lines = [
        re.sub(r"\s+", " ", line).strip()
        for line in text.splitlines()
    ]

    text = "\n".join(line for line in lines if line)

    amount = r"\d[\d ]*(?:[,.]\d+)?"
    currency = r"(?:PLN|EUR|USD|GBP|CHF|CZK|SEK|NOK|DKK)"

    pattern = re.compile(
        rf"""
        (?P<amount>
            {amount}
            (?:\s*[-–—]\s*{amount})?
        )
        \s+
        (?P<currency>{currency})
        \s+
        (?P<period>
            (?:(?:Net|Gross)\s+)?
            per\s+(?:hour|month|year|day)
            (?:\s*[-–—]\s*(?:B2B|UoP))?
        )
        """,
        re.IGNORECASE | re.VERBOSE
    )

    # Prefer the dedicated salary section.
    salary_section = re.search(
        r"(?im)^\s*Salary\s*$([\s\S]{0,300})",
        text
    )

    search_text = salary_section.group(1) if salary_section else text

    match = pattern.search(search_text)

    if not match:
        return None

    return re.sub(
        r"\s+",
        " ",
        match.group(0)
    ).strip()


# ============================================================


def get_generator(gen_params=None) -> RSSGenerator:
    return JustJoinItGenerator(gen_params)
