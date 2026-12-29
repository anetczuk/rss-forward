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
from rssforward.source.utils.htmlbuild import convert_line, convert_list, convert_title, convert_content
from rssforward.source.utils.selenium import selenium_get_content
from rssforward.source.utils.datacache import DataCache
from rssforward.source.utils.jobofferscrapper import JobOfferData, JobOffersProcessor

_LOGGER = logging.getLogger(__name__)


MAIN_NAME = "pracuj.pl"
MAIN_URL = "https://www.pracuj.pl/"


@unique
class ParamsField(Enum):
    FILTER = "filter"
    LABEL = "label"
    URL = "url"
    ITEMSPERFETCH = "itemsperfetch"
    RECENTDAYS = "recentdays"
    OUTFILE = "outfile"


class PracujPlGenerator(RSSGenerator):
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

            jobs_processor = PracujPlOffersProcessor(filter_label, filter_days)
            jobs_processor.visited_items_urls = self.visited_items_urls
            content = jobs_processor.get_offers_content(filter_url, filter_items)

            ret_dict[outfile] = content
        return ret_dict


class PracujPlOffersProcessor(JobOffersProcessor):

    def __init__(self, label, recent_days=777):
        super().__init__("pracuj.pl", label, MAIN_URL, recent_days)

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

    offers_links_list = soup.select('a[data-test*="link-offer"]')

    full_list: list[str] = []
    for offer_item in offers_links_list:
        offer_url = offer_item["href"]
        full_url: str = urljoin(items_url, offer_url)

        url_parts = urlsplit(full_url)
        clean_url = urlunsplit((url_parts.scheme, url_parts.netloc, url_parts.path, "", ""))

        if clean_url in full_list:
            continue
        full_list.append(clean_url)

    items_num = min(items_num, len(full_list))
    return full_list[0:items_num]


def get_offer_info(offer_url) -> JobOfferData:
    _LOGGER.info("getting offer details: %s", offer_url)

    # sleep_random(3)
    content = selenium_get_content(offer_url)
    if not content:
        _LOGGER.warning("unable to get job offer content")
        return None

    soup = BeautifulSoup(content, "html.parser")

    data_dict = extract_data_dict(soup)
    if data_dict is None:
        return None
    data_dict = get_nested_dict(data_dict, ["props", "pageProps"])

    # import pprint
    # pprint.pprint(data_dict)

    result = JobOfferData()
    result.url = offer_url
    result.id = data_dict["offerId"]

    queries_list = get_nested_dict(data_dict, ["dehydratedState", "queries"])
    if not queries_list:
        _LOGGER.warning("unable to get job data from url: %s", offer_url)
        return None
    query_data = queries_list[0]
    offer_data = get_nested_dict(query_data, ["state", "data"])
    offer_published = offer_data["publicationDetails"]["lastPublishedUtc"]

    attributes = offer_data["attributes"]

    result.title = attributes["jobTitle"]
    result.company = attributes["displayEmployerName"]

    # employment = attributes["employment"]
    # # full_remote = employment["entirelyRemoteWork"]
    # work_schedule = convert_work_schedule(employment["workSchedules"])
    # contract_types = convert_contract_data(employment["typesOfContracts"])
    # work_mode = convert_work_mode(employment["workModes"])

    # fill publish date
    result.posted_datetime = stringisoauto_to_date(offer_published)

    desc_sections = offer_data["sections"]

    for sec_item in desc_sections:
        sec_content = convert_to_section(sec_item)
        result.add_description(None, sec_content)

    return result


def convert_work_schedule(work_schedule_list):
    content_list = [item["name"] for item in work_schedule_list]
    if not content_list:
        return ""
    output = convert_list("Wymiar godzin:", content_list)
    return f"""{output}<br/>\n"""


def convert_contract_data(contract_data_list):
    content_list = []
    for item in contract_data_list:
        item_content = item["name"]
        salary = item["salary"]
        if salary:
            item_content += f""" {salary["from"]} - {salary["to"]}"""
            item_content += f""" {salary["currency"]["code"]} {salary["timeUnit"]["shortForm"]["name"]}"""
            item_content += f""" {salary["salaryKind"]["name"]}"""
        content_list.append(item_content)
    if not content_list:
        return ""
    output = convert_list("Rodzaj umowy:", content_list)
    return f"""{output}<br/>\n"""


def convert_work_mode(work_mode_list):
    content_list = [item["name"] for item in work_mode_list]
    if not content_list:
        return ""
    output = convert_list("Tryb pracy:", content_list)
    return f"""{output}<br/>\n"""


def convert_to_section(section_data):
    title = section_data.get("title")
    if title is None:
        return ""

    sub_sec_list = []

    model = section_data.get("model")
    if model is not None:
        model_content = convert_model(model)
        if model_content:
            sub_sec_list.append(model_content)

    sub_sections = section_data.get("subSections")
    if sub_sections is not None:
        for subsect in sub_sections:
            sub_content = convert_to_section(subsect)
            if sub_content:
                sub_sec_list.append(sub_content)

    if not sub_sec_list:
        return ""

    section_content = "<br/>\n".join(sub_sec_list)

    ret_content = ""
    if title:
        ret_content += """<!-- convert_to_section --><div style="margin-left: 12px">"""
        ret_content += convert_title(title)
        ret_content += section_content
        ret_content += "</div>\n"
    else:
        ret_content += f"{section_content}\n"
    return ret_content


def convert_model(model_data):
    title = None
    model_type = model_data["modelType"]

    if model_type == "open-dictionary":
        # section_name = model_data["dictionaryName"]
        items_list = []
        section_data = model_data["customItems"]
        items_list.extend([item_dict["name"] for item_dict in section_data])
        section_data = model_data["items"]
        items_list.extend([item_dict["name"] for item_dict in section_data])
        return convert_line(title, items_list, inline=True)

    if model_type == "open-dictionary-with-icons":
        # section_name = model_data["dictionaryName"]
        items_list = []
        section_data = model_data["customItems"]
        items_list.extend([item_dict["name"] for item_dict in section_data])
        section_data = model_data["items"]
        items_list.extend([item_dict["name"] for item_dict in section_data])
        return convert_list(title, items_list)

    if model_type == "bullets":
        section_data = model_data["bullets"]
        return convert_list(title, section_data)

    if model_type == "percentages":
        section_data = model_data["parts"]
        items_list = [f"""{item_dict["percent"]}% {item_dict["text"]}""" for item_dict in section_data]
        return convert_list(title, items_list)

    if model_type == "multi-paragraph":
        section_data = model_data["paragraphs"]
        return convert_content(title, section_data)

    if model_type == "gallery":
        # ignore
        return ""

    return f"<div>unhandled model type: {model_type}<br/>{model_data}</div>\n"


# ============================================================


def sleep_random(max_seconds):
    factor = 1000
    # ruff: noqa: S311
    rand_secs = random.randint(1, max_seconds * factor)  # nosec
    time.sleep(rand_secs / factor)


# ============================================================


def get_generator(gen_params=None) -> RSSGenerator:
    return PracujPlGenerator(gen_params)
