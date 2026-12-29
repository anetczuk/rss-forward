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

import random
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from rssforward.utils import stringisoauto_to_date
from rssforward.rssgenerator import RSSGenerator
from rssforward.source.utils.react import extract_data_dict, get_nested_dict
from rssforward.source.utils.htmlbuild import convert_line, convert_list
from rssforward.source.utils.selenium import selenium_get_content
from rssforward.source.utils.datacache import DataCache
from rssforward.source.utils.jobofferscrapper import JobOfferData, JobOffersProcessor

_LOGGER = logging.getLogger(__name__)


MAIN_URL = "https://theprotocol.it/"


@unique
class ParamsField(Enum):
    FILTER = "filter"
    LABEL = "label"
    URL = "url"
    ITEMSPERFETCH = "itemsperfetch"
    RECENTDAYS = "recentdays"
    OUTFILE = "outfile"


class TheProtocolGenerator(RSSGenerator):
    def __init__(self, params_dict=None):
        super().__init__()
        self.params = {}
        if params_dict:
            self.params = params_dict.copy()
        self.filters_list = self.params.get(ParamsField.FILTER.value)

        # implementation of simple cache
        self.visited_items_urls: DataCache = DataCache()

    def authenticate(self, _login, _password):
        return True

    def generate(self) -> dict[str, str]:
        _LOGGER.info("========== running theprotocol scraper ==========")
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

            jobs_processor = TheProtocolOffersProcessor(filter_label, filter_days)
            jobs_processor.visited_items_urls = self.visited_items_urls
            content = jobs_processor.get_offers_content(filter_url, filter_items)

            ret_dict[outfile] = content
        return ret_dict


class TheProtocolOffersProcessor(JobOffersProcessor):

    def __init__(self, label, recent_days=777):
        super().__init__("theprotocol.it", label, MAIN_URL, recent_days)

    def get_offers_links(self, items_url, items_num) -> list[str]:
        return get_offers_links(items_url, items_num)

    def get_offer_info(self, offer_url) -> JobOfferData:
        return get_offer_info(offer_url)


# ============================================================


def get_offers_links(items_url: str, items_num) -> list[str]:
    _LOGGER.info("accessing offers list: %s", items_url)
    response_text: str = selenium_get_content(items_url)
    if not response_text:
        message = f"unable to get content from url: {items_url}"
        raise RuntimeError(message)
    soup = BeautifulSoup(response_text, "html.parser")

    offers_content_list = soup.select('a[href*="szczegoly/praca"]')

    full_list: list[str] = []
    for offer_item in offers_content_list:
        offer_url: str = offer_item["href"]
        full_url: str = urljoin(items_url, offer_url)

        url_parts = urlsplit(full_url)
        clean_url = urlunsplit((url_parts.scheme, url_parts.netloc, url_parts.path, "", ""))

        if clean_url in full_list:
            continue
        full_list.append(clean_url)

    items_num = min(items_num, len(full_list))
    return full_list[0:items_num]


def get_offer_info(offer_url) -> JobOfferData:
    # sleep_random(3)

    _LOGGER.info("getting offer details: %s", offer_url)
    content = selenium_get_content(offer_url)
    if not content:
        _LOGGER.warning("unable to get job offer content")
        return None

    soup = BeautifulSoup(content, "html.parser")

    data_dict = extract_data_dict(soup)
    if data_dict is None:
        return None
    data_dict = get_nested_dict(data_dict, ["props", "pageProps", "offer"])

    attributes = data_dict["attributes"]

    # result = JobOfferData(url=offer_url)
    result = JobOfferData()

    result.url = data_dict["offerUrl"]
    result.id = data_dict["id"]
    result.title = attributes["title"]["value"]
    result.company = attributes["employer"]["name"]

    offer_published = data_dict["publicationDetails"]["lastPublishedUtc"]
    result.posted_datetime = stringisoauto_to_date(offer_published)

    # fill description
    desc_sections = data_dict["textSections"]

    for sec_item in desc_sections:
        sec_content, _succeed = convert_to_section(sec_item)
        result.add_description(None, sec_content)

    # offer_desc = ""
    # for sec_item in desc_sections:
    #     sect_desc, found = convert_to_section(sec_item)
    #     offer_desc += sect_desc
    #     if found is False:
    #         _LOGGER.warning("unhandled section type: %s on address: %s", sec_item, offer_url)

    return result


def convert_to_section(section_data):
    section_type = section_data.get("type")
    if section_type is None:
        return "", False

    elems = section_data.get("elements")
    if elems is None:
        return "", False

    if section_type == "technologies-expected":
        return convert_line("Wymagane:", elems), True

    if section_type == "technologies-optional":
        return convert_line("Mile widziane:", elems), True

    if section_type == "technologies-os":
        return convert_line("System operacyjny:", elems), True

    if section_type == "about-project":
        return convert_line("O projekcie:", elems, inline=False), True

    if section_type == "responsibilities":
        return convert_list("Zakres obowiązków:", elems), True

    if section_type == "requirements-expected":
        return convert_list("Wymagania:", elems), True

    if section_type == "requirements-optional":
        return convert_list("Mile widziane:", elems), True

    if section_type == "work-organization-work-style":
        return convert_list("Tak pracujemy:", elems), True

    if section_type == "training-space":
        return convert_list("Możliwości rozwoju:", elems), True

    if section_type == "offered":
        return convert_list("Oferujemy:", elems), True

    if section_type == "benefits":
        return convert_list("Benefity:", elems), True

    if section_type == "development-practices":
        return convert_list("Tak pracujemy nad projektem:", elems), True

    if section_type == "work-organization-team-members":
        return convert_list("Zespół:", elems), True

    if section_type == "work-organization-team-size":
        return convert_line("Wielkość zespołu:", elems), True

    if section_type == "recruitment-stages":
        return convert_line("Etapy rekrutacji:", elems), True

    if section_type == "about-us":
        return convert_line("O firmie:", elems, inline=False), True

    if section_type == "about-us-description":
        return convert_line("O firmie:", elems), True

    if section_type == "additional-module":
        return convert_line("Dodatkowe informacje:", elems), True

    if section_type == "work-time":
        return convert_list("Podział pracy:", elems), True

    if section_type == "about-us-gallery":
        return "", True

    if section_type == "about-hr-consulting-agency-client":
        return convert_line("O kliencie agencji:", elems, inline=False), True

    _LOGGER.warning("unhandled section type: %s", section_type)
    return f"<div>unhandled type: {section_type}<br/>{elems}</div>\n", False


def match_nested(item_list, nested_list):
    if not nested_list:
        return item_list
    sub_list = []
    tag = nested_list[0]
    for item in item_list:
        found = item.find(tag)
        if found:
            sub_list.append(found)
    return match_nested(sub_list, nested_list[1:])


# ============================================================


def sleep_random(max_seconds):
    # ruff: noqa: S311
    rand_secs = random.randint(1, max_seconds)  # nosec
    time.sleep(rand_secs)


# ============================================================


def get_generator(gen_params=None) -> RSSGenerator:
    return TheProtocolGenerator(gen_params)
