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

import pprint
import random
import json
import re
from urllib.parse import urljoin
import requests

from bs4 import BeautifulSoup

from rssforward.utils import stringiso_to_date
from rssforward.rssgenerator import RSSGenerator
from rssforward.source.utils.jobofferscrapper import JobOfferData, JobOffersProcessor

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

        # implementation of simple cache
        self.visited_offers_urls: JobOffersProcessor.OfferDataCacheDict = {}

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

            jobs_processor = BulldogjobOffersProcessor(filter_label, filter_days)
            jobs_processor.visited_offers_urls = self.visited_offers_urls
            content = jobs_processor.get_offers_content(filter_url, filter_items)

            ret_dict[outfile] = content
        return ret_dict


class BulldogjobOffersProcessor(JobOffersProcessor):

    def __init__(self, label, recent_days=777):
        super().__init__("bulldogjob.pl", label, MAIN_URL, recent_days)

    def get_offers_links(self, items_url, items_num) -> list[str]:
        return get_offers_links(items_url, items_num)

    def get_offer_info(self, offer_url) -> JobOfferData:
        return get_offer_info(offer_url)


# ============================================================


def get_offers_links(items_url: str, items_num) -> list[str]:
    response = requests.get(items_url, headers=HEADERS, timeout=20)
    # response.raise_for_status()

    if response.status_code not in (200, 204):
        message = f"unable to get data: {response.status_code}"
        raise RuntimeError(message)

    soup = BeautifulSoup(response.text, "html.parser")

    offers_content_list: list[str] = []

    for link in soup.find_all("a", href=True):
        href: str = link["href"]
        if "/companies/jobs/" in href and href != items_url:
            full_url: str = urljoin(items_url, href)
            offers_content_list.append(full_url)

    items_num = min(items_num, len(offers_content_list))
    return offers_content_list[0:items_num]


def get_offer_info(offer_url) -> JobOfferData:
    _LOGGER.info("getting offer details: %s", offer_url)

    response = requests.get(offer_url, headers=HEADERS, timeout=20)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    match = re.search(r"/jobs/(\d+)", offer_url)
    offer_id = match.group(1) if match else ""

    result = JobOfferData(url=offer_url, id=offer_id)

    ## old approach: using "application/ld+json" and checking for @type == JobPosting
    for script in soup.find_all("script", type="application/json"):
        try:
            data = json.loads(script.string or script.get_text())

        except (json.JSONDecodeError, AttributeError, TypeError):
            continue

        items = data if isinstance(data, list) else data.get("@graph", [data])

        for item in items:
            item_job = item["props"]["pageProps"]["data"]["job"]
            if item_job["__typename"] != "Job":
                continue

            result["id"] = item_job["id"]
            result["title"] = item_job["position"]
            result["company"] = item_job["company"]["name"]

            offer_published = item_job["publishedAt"]
            result["date_posted"] = offer_published
            result.posted_datetime = stringiso_to_date(offer_published)
            result["valid_through"] = item_job["endsAt"]

            result.add_description("What you will do", item_job["details"])
            result.add_description("What we expect", item_job["requirements"])

            try:
                benefits_list = []
                for benefit_item in item_job["benefits"]:
                    benefits_list.append( benefit_item["localizedName"] )
                benefits = "</br>\n".join(benefits_list)
            except:
                pprint.pprint(item_job["benefits"])
                raise

            result.add_description("Benefits", benefits)

    # Extract salary
    text = soup.get_text(" ", strip=True)
    result.salary = extract_salary(text)

    return result


def extract_salary(page_text: str) -> str | None:
    # Supports:
    # From 20 400 PLN
    # 415 000 - 490 000 PLN
    # 415,000 - 490,000 PLN

    pattern = re.compile(
        r"(?:From\s*)?"
        r"(\d[\d\s.,]*)"
        r"(?:\s*[-–—]\s*(\d[\d\s.,]*))?"  # noqa: RUF001
        r"\s*(PLN|EUR|USD|GBP)\b",  # pylint: disable=W1404
        re.IGNORECASE,
    )

    match = pattern.search(page_text)

    if not match:
        return None

    def parse_amount(value: str) -> int:
        return int(re.sub(r"\D", "", value))

    min_amount = parse_amount(match.group(1))
    max_amount = parse_amount(match.group(2)) if match.group(2) else None

    currency = match.group(3).upper()

    # Search context before and after the salary
    salary_context = page_text[max(0, match.start() - 100) : match.end() + 150].lower()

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
    elif any(word in salary_context for word in ("b2b", "+ vat")):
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
